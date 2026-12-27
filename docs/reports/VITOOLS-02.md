# VITOOLS-02 report

Round 2 (milestones R2-M1…R2-M6) of the ViTools repository build, on draft
PR #1 (`build/foundation` → `main`, https://github.com/Vioxniv/vitools/pull/1).
Every number below was cross-checked against the repo and the GitHub API on
2026-12-27; anything not checked is marked "not verified".

## Outcome

**Yes — PR #1 is ready to merge**, with one remaining verification step: the
orchestrator's push of the final R2-M6 head must be observed green on all CI
jobs before the merge (the round-2 done-rule; the M6 commits were local at
report time). The one main reason: **no known code defect remains** — every
finding from every reviewer (round-1 review, the automated review bot, and
the R2-M6 strict review) is fixed with a regression test that was shown
failing before the fix, every local gate is green (526 tests, mypy strict,
ruff, validate --strict --check-drift, `vitools check` 7/7), and CI is green
on all jobs — verify matrix on 3 OSes, the real-clients job, and the
release-dry-run matrix — on every pushed head including the last one
(`11cb7a5`, runs 52055892514 + 52055897246, both success). The remaining
caveats are owner actions (make the repo public, create the tag) or
explicitly documented not-verified items, not code defects.

## Milestones

| Milestone | State | Commit | Local gate | CI run and result |
| :-- | :-- | :-- | :-- | :-- |
| R2-M1 Review findings | done | `98eebee` | green: ruff + format, mypy strict both packages (incl. `--platform win32`), 394 tests, validate --strict --check-drift, check 7/7 | runs 52045688350 (push) + 52045693829 (PR) — **success** all jobs. First push `9d10763` failed windows-latest only (CRLF cache-fixture sha mismatch, runs 52044975613 + 52044980510); fixed in `98eebee` |
| R2-M2 [asr] extra | done | `2a748e6` | green, 436 tests; base venv 57 MiB installed; truly-absent-env proof (74 behavioral tests in a base-only venv) | runs 52047719139 + 52047723536 — **success** |
| R2-M3 Real clients | done | `216427d` (incl. Windows isolation fix; M3 head `8eac894`) | green, 484 tests (486 after the isolation fix); `vitools clients` exit 0 locally | runs 52050296192 + 52050299877 (`8eac894`, incl. the new clients job) — **success**; runs 52051198053 + 52051201590 (`216427d`) — **success** |
| R2-M4 Release rehearsal | done | `99ca5b8` | green, 513 tests; dry-run exit 0 with digests verified via `shasum -a 256 -c`; clean-venv proof exit 0 | runs 52053579264 + 52053583689 — **success** all jobs incl. release-dry-run on 3 OSes. M4 head `c12afc8` failed windows-latest (.exe assertions, runs 52052536676 + 52052540890); `d1eb34b` still failed (runs 52053099650 + 52053103858); fixed in `99ca5b8` |
| R2-M5 Extension proof + live-test decision | done | `74f5905` | green, 519 tests; temp-copy newcomer gates all green (tool + skill + dummy harness) | runs 52055377099 + 52055380752 — **success**. Live speech transcription NOT RUN (ffmpeg absent) |
| R2-M6 Final review + guide + this report | in progress | `35e294e` (review fixes), `c9284b0` (reviewing guide), plus this report and the STATUS/decisions update | green: ruff check + format (125 files), mypy strict 34 files, **526 tests** (519 + 7 new), validate --strict --check-drift clean, `vitools check` 7/7 — all exit 0 | **pending**: M6 commits are local on `r2/m6-review` at report time; the orchestrator merges, pushes, and observes CI. Last pushed head `11cb7a5` is green (runs 52055892514 + 52055897246, both success, all jobs) |

Intermediate docs commits between milestones (all CI green): `d39dbd6`
(runs 52046014088 + 52046017582), `269e934` (52048059126 + 52048064494),
`b11aa3e` (52050784320 + 52050787649), `b4a1bde` (52051506276 +
52051510800), `f8a1142` (52054065910 + 52054070984), `11cb7a5`
(52055892514 + 52055897246).

## Review findings

Every finding on the PR from any reviewer, up to the final commit. Comment
and reply ids are GitHub review-comment ids on PR #1 (verified via
`gh api repos/Vioxniv/vitools/pulls/1/comments --paginate`). "An automated
review bot" posted the five bot findings; the owner replied to each.

| Finding | Real? | Test that failed before the fix | Fix commit | Reply posted |
| :-- | :-- | :-- | :-- | :-- |
| Round-1 strict review: 9 findings on the diff (HIGH: Unicode-confusable blocked-folder bypass via NFKC/casefold; malformed-YAML cache-note crash; frontmatter round-trip; secret-scanner pattern gaps + blanket exemption; dead code; docs mismatches) | yes (all 9) | +32 regression tests shown failing before their fixes (365 tests green after) | round-1 M6 commits (`71f1699`, `f66a83c`, `a9097a8`, `66eb1c1`, `8e91451` + docs) | n/a — pre-PR review; reported in `docs/reports/VITOOLS-01.md` and `docs/decisions.md` (2026-12-26 M6) |
| Bot A1: malformed cache notes crash transcription (`pipeline.py`, Medium) | yes | 9 A1 regression tests in `test_pipeline_cache.py` (crashes + silent invalid hits), shown failing; plus the Windows CRLF fixture failure at `test_pipeline_cache.py:219` on windows-latest (run 52044975613) | `1c18104` (+ `98eebee` Windows byte-fixture correction) | yes — comment reply id 5064125725 |
| Bot A2: audio download has no timeout (`media.py`, Medium) | yes | download-deadline tests in `test_media_timeouts.py` (e.g. `test_download_deadline_raises_typed_error_and_cleans_temp_dir`), shown failing; deadline verified empirically against yt-dlp on a loopback server | `5dbf41b` | yes — id 5064125784 |
| Bot A3: ffmpeg timeout becomes internal error + stdin inherited (`media.py`, Low) | yes (with one correction: exit code is 7, not 6 — taxonomy kept) | `test_ffmpeg_timeout_maps_to_asr_failed_and_stdin_is_devnull` + a real hanging fake-ffmpeg POSIX test, shown failing | `c96570b` | yes — id 5064125850 (includes the exit-code correction) |
| Bot: Windows isolation misses USERPROFILE (`clients.py`, Medium) | yes | `test_isolated_env_redirects_windows_profile_vars_on_every_os` + `test_isolated_env_redirects_windows_vars_with_posix_style_base` — both shown failing (real profile path leaked through) before the fix | `216427d` | yes — id 5064294417 |
| Bot: Windows install-proof tests fail on `.exe` suffix (`test_release_script.py`, Medium) | yes (found after M4 head `c12afc8` failed windows-latest) | `test_verify_install_runs_version_and_handshake` — failed at `test_release_script.py:531` on `c12afc8` (run 52052536676) and at `:538` on `d1eb34b` (run 52053099650), both windows-latest | `d1eb34b` + `99ca5b8` (assert via `Path(...).stem`) | yes — id 5064436847 (notes the bot reviewed older commit `c12afc8`; green-CI evidence: run 52055377099) |
| R2-M6 review: `vitools validate` crashes with raw tracebacks on a malformed `pyproject.toml` or an unreadable SKILL.md / skill dir | yes — demonstrated live (corrupted copy → `TOMLDecodeError` traceback; `chmod 000` → `PermissionError` traceback) | `test_malformed_pyproject_is_a_finding_not_a_crash`, `test_malformed_pyproject_in_scanned_package_is_a_finding_not_a_crash`, `test_unreadable_skill_file_is_a_finding_not_a_crash`, `test_unreadable_skill_dir_is_a_finding_not_a_crash` — all 4 shown failing before the fix | `35e294e` (on `r2/m6-review`) | n/a — found in the R2-M6 local review; fix awaits the orchestrator's merge + push (no PR comment thread exists for it yet) |
| R2-M6 review: manifest-declared read paths (`[[skills]] path`, logo) not containment-checked — a resolvable `../outside` claim passed validate green (exit 0) while sync vendored outside-repo files into committed output | yes — demonstrated live in a temp copy | `test_claimed_path_escaping_the_repo_is_rejected`, `test_sync_refuses_skill_path_outside_the_repo`, `test_icon_logo_outside_the_package_dir_is_refused` — all 3 shown failing before the fix | `35e294e` (on `r2/m6-review`) | n/a — same as above |

Correction to the round-2 plan's finding list: it enumerated six bot
findings, but the GitHub API shows **five** bot finding threads — plan items
(5) and (6) are the same thread (bot comment id 5064339851, bug id
4caac746…; owner reply id 5064436847). The table above uses the verified
five. No issue comments and no formal reviews (approve/request-changes)
exist on the PR; the bot also left two stale-review markers.

## CI history

Every run on `build/foundation` this round (from the round-2 baseline
`9d17246` through the last pushed head `11cb7a5`), verified against
`gh run list --branch build/foundation`. Each commit produced a push run and
a pull_request run; both are listed as "push / PR".

| Head | Runs (push / PR) | Result | Cause / note |
| :-- | :-- | :-- | :-- |
| `9d17246` (round-2 baseline) | 52042188916 / 52042193004 | success | round-1 final head, green on all 3 OSes |
| `9d10763` | 52044975613 / 52044980510 | **failure** | windows-latest `verify` only: CRLF cache-fixture sha mismatch — `test_pipeline_cache.py:219` "cached note invalid" warning assertion (text-mode fixture writes rewrote body bytes on Windows) |
| `98eebee` (R2-M1) | 52045688350 / 52045693829 | success | byte-mode fixtures fix; all jobs green |
| `d39dbd6` (docs) | 52046014088 / 52046017582 | success | — |
| `2a748e6` (R2-M2) | 52047719139 / 52047723536 | success | — |
| `269e934` (docs) | 52048059126 / 52048064494 | success | — |
| `8eac894` (R2-M3 head) | 52050296192 / 52050299877 | success | first run of the new `clients` job — green |
| `b11aa3e` (docs) | 52050784320 / 52050787649 | success | — |
| `216427d` (Windows isolation fix) | 52051198053 / 52051201590 | success | — |
| `b4a1bde` (docs) | 52051506276 / 52051510800 | success | — |
| `c12afc8` (R2-M4 head) | 52052536676 / 52052540890 | **failure** | windows-latest `verify` only: `.exe` suffix — `test_release_script.py:531` `version_call[0].endswith("demo-tool")` |
| `d1eb34b` | 52053099650 / 52053103858 | **failure** | windows-latest `verify` only: remaining `.exe` assertion — `test_release_script.py:538` `handshake["command"][0].endswith("demo-tool-mcp")` (`demo-tool-mcp.exe`) |
| `99ca5b8` (R2-M4 final) | 52053579264 / 52053583689 | success | `Path(...).stem` assertions; all jobs incl. release-dry-run on 3 OSes green |
| `f8a1142` (docs) | 52054065910 / 52054070984 | success | — |
| `74f5905` (R2-M5) | 52055377099 / 52055380752 | success | — |
| `11cb7a5` (last pushed head) | 52055892514 / 52055897246 | success | all jobs green (verify 3 OSes, clients, release-dry-run 3 OSes) |
| R2-M6 head (`35e294e`…) | — | **not run** | M6 commits local on `r2/m6-review` at report time; orchestrator pushes and observes |

No cancelled runs this round (round-1 had two concurrency cancellations,
`96ba73c` and `e0084a4`, before the baseline). The three failure causes, all
confirmed from the failed-job logs: (a) `9d10763` CRLF fixture sha mismatch
on Windows; (b) `c12afc8` `.exe` endswith assertion in the version check;
(c) `d1eb34b` remaining `.exe` endswith assertion in the handshake check.
All three were windows-latest `verify` only; every other job on those runs
passed.

## Real client results

From the R2-M3 evidence (encoded checks in `vitools clients`, run live on
2026-12-27 on macOS arm64 inside a fresh temporary home — no sign-in, no API
key, no token; real config folders snapshotted before/after and
byte-identical). Both catalog units (`yt-md` tool + `vitools-meta` bundle)
target all eight harnesses; five skills total; one MCP server (`yt-md`).
Versions pinned in repo-root `clients.toml`.

| Client | Version | Commands run | Result | What it proved | What it did not |
| :-- | :-- | :-- | :-- | :-- | :-- |
| Claude Code | 2.1.358 | `--version`; `plugin validate --strict` (root + both plugins); `plugin marketplace add <repo-path>`; `plugin install yt-md@vitools` + `vitools-meta@vitools`; `plugin list --json`; `plugin details` ×2 | **pass** | real validator accepts the root marketplace and both plugins with no icon warning and no README advice (after the generator began emitting `.claude-plugin/icon.png` + the README install line); credential-free marketplace add + install; `list --json` reports id/version/enabled and the MCP server (command uvx, timeout 600000); `details` reports all 5 skills | server connection through the committed config (fails pre-release by design: private repo, no tag); any sign-in-gated surface |
| Codex | 0.180.0 | `--version`; `plugin marketplace add <repo-path>`; `plugin add` ×2; `plugin list --json`; `mcp list --json` | **pass** | credential-free marketplace add + plugin add; `list --json` reports pluginId/version/enabled and accepts the generated marketplace policies as-is (installPolicy AVAILABLE / authPolicy ON_INSTALL); `mcp list --json` reports the `yt-md` server (enabled, transport command uvx + args) | server connection through the committed config (pre-release); sign-in-gated surfaces |
| OpenCode | 1.19.6 | `--version`; `mcp list` in a temp project holding the committed `adapters/configs/opencode.jsonc`; `mcp list` in a temp project with a `vitools configs --local`-derived config | **pass** | the V2 `mcp.servers.<id>` shape is accepted (server registered in `mcp list`); a REAL connection through the client: the local-workspace override config reports the server **connected** (real MCP handshake); also found: V1 flat shape still accepted, and a V2 entry missing `command` is silently dropped (assertions check the server name in output, not the exit code) | connection through the COMMITTED config (impossible pre-release: private + untagged — correction 21); OpenCode versions other than the pinned 1.19.6 (the "1.18.25+" boundary is owner-provided context, not verified) |
| Mistral Vibe | 3.2.9 | `--version`; `config schema`; jsonschema (Draft 2020-12) validation of the generated `mistral-vibe.config.toml` against Vibe's own schema | **not verified** (config schema VALID) | runs credential-free; the generated standalone config conforms to Vibe's own config schema, with every `[[mcp_servers]]` name asserted against the manifests | plugin loading — no supported no-account plugin list/validate/inspect command exists in 3.2.9 and loading needs sign-in; manual five-line check in `docs/manual-checks.md` |
| Cursor | — | manual procedure only (`docs/manual-checks.md`) | not run | — | no automated credential-free client exists; not verified |
| Google Antigravity | — | manual procedure only (`docs/manual-checks.md`) | not run | — | no automated credential-free client exists; not verified |

## Sizes and speed

Measured on macOS arm64, Python 3.12.16, uv 0.14.0, 2026-12-27 (R2-M2
entry in `docs/decisions.md`; installed size = `du -sk` of a fresh venv,
download size = sum of Content-Length over unique wheel URLs in uv's
verbose log). Platform: macOS arm64 only — Linux numbers are resolution
dry-runs, Windows not measured.

| Metric | Base | With `[asr]` extra |
| :-- | :-- | :-- |
| Download size (macOS arm64) | ~18 MB (47 wheels) | ~314 MB total (70 wheels); the extra adds ~296 MB |
| Installed size (macOS arm64) | 57 MiB | 1144 MiB total; the extra adds ~1087 MiB (recorded in `vitool.toml` as `approximate_installed_size_mb = 1087`) |
| Download size (Linux x86_64, resolution dry-run only) | ~19 MB / 42 packages | ~134 MB / 56 packages (adds faster-whisper + onnxruntime) |
| Installed size (Linux) | **not verified** (no Docker on the build machine) | **not verified** |
| Cold start, `yt-md-mcp` initialize + tools/list, WARM file cache | 0.803 s first / 0.263–0.267 s subsequent | 0.262–0.270 s |
| True cold start (empty uv cache) | **not measured** — not measurable on this machine; only warm-cache numbers are claimed | same |

Lazy imports keep both environments fast despite the ~1.1 GiB with-extra
install. The round-1 "290 MB" (compressed download) and "1.1 GB" (installed)
figures are reconciled: both were right, measuring different things.

## Extension test

All three contributor guides were followed LITERALLY in a temporary copy of
the worktree (rsync, `.git` excluded; no doc step needs git metadata):

- **Tool** (`docs/adding-a-tool.md`, tool `probe-notes`, one MCP echo tool +
  one CLI echo command): **5 hand-edited files** — `src/probe_notes/notes.py`,
  `cli.py`, `mcp_server.py`, `vitool.toml` (tools list), and
  `skills/probe-notes/SKILL.md` (the latter four scaffolded first, then
  hand-edited); 6 further files scaffolded untouched.
- **Skill** (`docs/adding-a-skill.md`, skill `probe-checklist` into the
  existing `vitools-meta` bundle): **1 hand-edited file** —
  `skills/probe-checklist/SKILL.md`; the scaffolder appended the `[[skills]]`
  claim to `bundles/vitools-meta/bundle.toml` itself.
- **Harness** (`docs/adding-a-harness.md`, dummy ninth harness
  `dummy-harness`): **10 hand-edited files** — the adapter module,
  `adapters/__init__.py` (two edits), THREE schema files (one enum value in
  each of vitool/bundle/catalog), `tests/conftest.py`,
  `tests/test_manifest.py`, `tests/test_configs_extras.py`, `catalog.toml`,
  and the targeting unit's `vitool.toml`.
- Generated (not hand-edited): **36 files touched** by sync/regenerate
  (17 new + 19 modified).

Doc steps that were unclear, and the fixes committed from the findings:

1. `adding-a-harness.md` quoted a STALE protocol block (missing the `extras`
   parameter) and claimed mypy --strict verifies it — an adapter built from
   it passed mypy/sync/validate but crashed `vitools configs` with a
   TypeError. Fix: adapter-signature regression test `6935701` + doc rewrite
   `6664f37` (mypy does not catch module/protocol signature drift).
2. The golden-fixture regeneration step was vacuous before the conftest edit
   ("dummy-harness: 0 file(s)") — documented in `6664f37`.
3. Hardcoded-harness tests break when a ninth harness is added — the guide
   now names exactly which to update (measured: 3 failed before the fixes in
   the copy); the real-repo tests were deliberately left unchanged.
4. The skill scaffolder produced bodies citing a nonexistent
   `bundles/<skill-slug>/bundle.toml` and told the newcomer to run commands
   that fail with "unknown slug" — fixed in `4a10cf2` (owner-aware bodies +
   honest created/updated CLI report, 5 regression tests).
5. `adding-a-tool.md` never mentioned writing tests for the domain logic
   although the aggregate gate runs pytest over every package — step 4 now
   requires them (`6664f37`).

**Harness-doc truth: STATED, not reduced.** The owner's "one enum value"
phrasing does not match the three-schema reality; the guide now states the
true count (10 hand-edited files) with a measured table. Reduction was
rejected (it would redesign the schema system).

**Live speech transcription NOT RUN**: `command -v ffmpeg` printed nothing
and exited 1 (ffmpeg absent, re-verified 2026-12-27); system installs are
prohibited and a model download is permitted only if ffmpeg is already
installed, so no workaround was attempted.

## Decisions I made

All recorded with reverse paths in `docs/decisions.md` (round-2 sections +
the R2-M6 entry). The round-2 decisions:

| Decision | Why | How to reverse it |
| :-- | :-- | :-- |
| Exit 6 is the shared "missing prerequisite" class (`YT_ASR_NOT_INSTALLED` alongside `YT_MISSING_FFMPEG`/`YT_MISSING_JS_RUNTIME`); `YT_ASR_FAILED` stays 7 | all three mean "a prerequisite is absent; install it and re-run" (owner-specified) | give the new code its own exit number; update `ERROR_EXIT_CODES` + the restated test table |
| `[runtime.extras]` schema shape: object keyed by extra name, values require `purpose` + `approximate_installed_size_mb` | TOML `[runtime.extras.asr]` tables map naturally; the key doubles as the `--extra` identifier | restructure schema + pydantic model + the yt-md declaration together |
| `vitools configs --extra <tool>:<extra>` threads the extra ONLY through standalone configs; committed `plugins/**` keep the base form (byte-identical) | committed envelopes must not change when printing an extra variant | drop the parameter and the flag |
| Download deadline enforced via a yt-dlp progress hook (not a killable child process), with accepted limitation: hooks fire only during transfer, so stuck connection setup is bounded per-operation by `socket_timeout` | keeps error mapping unchanged, no second Python environment, no stderr parsing; verified empirically that a hook exception interrupts the transfer | remove the hook/params and the `_DownloadDeadlineExceeded` mapping (re-opens the infinite hang) |
| `shippable_units` empty-bundle rule: skill-less bundles ship nothing (generator output only; `vitools list` still shows them) | round-1 made bundle `skills` optional for scaffolding; the generator must not emit full plugin dirs for empty bundles | drop the `shippable_units` filter calls (re-opens empty-bundle shipping) |
| `vitools clients` is a separate command from `vitools check` | `check` is fully offline; `clients` needs network (downloads pinned clients); CI runs it in a separate job | merge into `check` (would make the offline gate network-dependent) |
| Pinned client versions live in one repo-root `clients.toml` | CI and docs must read the same place without importing Python | move the table into a Python module and delete the file |
| Icon + README install line are generator-core outputs (not adapter outputs); declared logos copied byte-identical when compliant, deterministic brand tile otherwise | adapters are pure (no disk); the icon needs asset bytes and the README line needs catalog values | emit from the adapter (breaks purity) or silently re-encode (loses the author's art) |
| Windows profile vars (USERPROFILE/APPDATA/LOCALAPPDATA/HOMEDRIVE/HOMEPATH/OneDrive/TEMP) redirected on EVERY OS in `isolated_env` | the isolation contract must be host-independent and testable anywhere; Node/npm resolve home from USERPROFILE on Windows | drop the added env assignments (re-opens the Windows profile escape) |
| Release-test binary assertions compare `Path(...).stem` | platform-correct for the Windows `.exe` suffix without weakening the containment/exit-code assertions | restore `endswith` (re-breaks windows-latest) |
| Harness-doc truth STATED not reduced (true count 10 hand-edited files) | collapsing the three schema enums into one canonical place would redesign the schema system | derive the three schema enums from one source at sync time and re-measure |
| CI-history correction in VITOOLS-01 + new done-rule: a milestone is done only when its local gate passes AND CI is green on all jobs for its pushed commit | round-1 marked milestones done while their pushed commits had red CI | revert to local-gate-only done (not recommended) |
| R2-M6: `run_validation` guards every check against `OSError` (findings, not tracebacks) + point guards (`_load_pyproject`, skill-doc read, ownership existence check) | demonstrated crashes on malformed pyproject.toml and unreadable SKILL.md; `vitools check` promises to never raise | remove the guards (re-opens the traceback surface) |
| R2-M6: `path_stays_inside` containment for manifest-declared read paths (relative, no `..`, resolved inside the base) in the validator, skill vendoring, and the icon logo read | demonstrated: a resolvable `../outside` claim passed validate green while sync vendored outside-repo files | remove the checks (re-opens the outside-repo read) |
| R2-M6: `docs/reviewing-pr-1.md` linked from `CONTRIBUTING.md` ("Where to start") rather than STATUS.md | CONTRIBUTING.md is the entry point for human reviewers; STATUS.md is a build tracker | move the link (one line either way) |

## Not verified

- **CI on the R2-M6 head** — the M6 commits (`35e294e`, `c9284b0`, this
  report) are local on `r2/m6-review` at report time; the orchestrator's
  push + observed-green run is the remaining step before merge.
- **Installs for other people** — the repo is private and no per-tool tag
  exists, so every generated `uvx git+https://…` command fails for others
  (by design pre-release; owner action).
- **Mistral Vibe plugin loading** — config schema VALID, but loading needs
  sign-in; manual check documented, not run.
- **Cursor and Antigravity** — manual procedures only, not run.
- **Live ASR tiers (2/3)** — never ran: ffmpeg absent, model downloads
  prohibited; only the captions tier ran live (round 1, once, successfully).
- **Linux/Windows installed sizes** — resolution dry-run only (no Docker, no
  Windows host); true cold-cache startup not measured (warm cache only).
- **Real-mode release path end-to-end** — `gh release create --draft` covered
  only by unit tests with a faked subprocess seam; no tag exists and creating
  one is prohibited; `release.yml` has never executed.
- **The uvx direct-reference `[asr]` form against the real GitHub remote** —
  verified against a `git+file://` remote instead (repo private + untagged).
- **OpenCode versions other than pinned 1.19.6**; the committed-config
  server connection (pre-release by design).
- **Windows runtime behavior beyond CI** — no real Windows workstation;
  process-tree kill uses the documented fallback.
- **MCP SDK versions other than 2.4.1**; `npx skills` never run.
- Future yt-dlp behavior (minimum-only dependency, correction 17).

## Known problems and risks

Most serious first:

1. **Installs do not work for anyone else yet** — private repo + no
   `<tool>-v<version>` tag; every generated install command fails for others
   until the owner makes the repo public and pushes the tag.
2. **The R2-M6 head has not been through CI** — local gate green (526
   tests), but the round-2 done-rule requires an observed-green push before
   merge.
3. **Vibe plugin loading unverified** (needs sign-in) and Cursor/Antigravity
   unchecked — three of eight harnesses have no automated proof.
4. **Live ASR untested** — Tier 2/3 code paths covered only by offline fakes.
5. **Real-mode release path untested end-to-end** — first real tag may
   surface issues (mitigated: the dry-run rehearses every other step on 3
   OSes in CI on every PR).
6. **Linux installed size unmeasured** and true cold-cache startup
   unmeasured — only dry-run/warm-cache numbers exist.
7. **SBOM is not byte-deterministic** (uv embeds a timestamp + random
   serialNumber) — accepted: digests are computed over the same run's
   artifacts; normalizing would tamper with a security artifact.
8. **Secret scanner skips text files over 1 MB** (`MAX_SCAN_BYTES`) — a
   deliberate performance bound; no repo file approaches it today.
9. **`vitools bump` reads pyproject/`__init__.py` without an OSError guard**
   — an unreadable file there produces a traceback (owner-run command on
   authored files; `load_units` itself is fully guarded). Low severity;
   candidate hardening next round.
10. **`_probed_version` maps a version mismatch to "not available" (not
    "fail")** — a client reporting a different version than pinned would be
    skipped rather than fail the gate; unlikely (the version is in the
    invocation argv) but a soft spot worth tightening.

## Needs the owner

1. **Make the repository public** (installs require it — correction 21).
   Recommendation: do it together with the first tag.
   Command: `gh repo edit Vioxniv/vitools --visibility public`
2. **Merge PR #1** (https://github.com/Vioxniv/vitools/pull/1) after the
   orchestrator's push of the R2-M6 head is observed green on all jobs.
   Recommendation: merge once that run is green; I may not merge.
3. **Create and push the first per-tool tag** on the merge commit:
   `git tag yt-md-v0.1.0 <merge-sha> && git push origin yt-md-v0.1.0` —
   triggers `release.yml` (tag verification, wheel, CycloneDX SBOM,
   SHA-256 digests, DRAFT release only). Recommendation: tag only after one
   green CI run on the merged main, then review and publish the draft
   manually.
4. **The `[asr]` extra decision is now IMPLEMENTED** (R2-M2) — no decision
   needed; if you want it reverted, move the two speech dependency lines
   back into `dependencies` in `packages/yt-md/pyproject.toml` and re-run
   `uv run vitools sync`.
5. **Install ffmpeg and deno** on machines where live audio/ASR should work
   (`brew install ffmpeg deno`) — optional; the captions tier works without
   them and `yt-md doctor` reports their absence. Then run one live ASR
   transcription to validate Tiers 2–3.
6. **Register the marketplaces** in harness clients once public (e.g.
   `claude plugin marketplace add Vioxniv/vitools`) — owner-only action; see
   `docs/install.md`.
7. **Run the manual client checks** in `docs/manual-checks.md` (Mistral Vibe
   five-liner, Cursor, Antigravity) and record date/version/outcome in the
   release notes.
8. **Review `docs/decisions.md`** — especially the OpenCode V2-vs-V1 call,
   the exit-6 shared class, the progress-hook accepted limitation, and the
   R2-M6 containment guards — and reverse any you disagree with (each entry
   has a reverse path).

## Suggested next round

1. Observe the R2-M6 head green in CI, merge PR #1, make the repo public,
   and push the `yt-md-v0.1.0` tag — then review/publish the draft release
   (converts every "pre-release" caveat above into verified fact).
2. Run the manual client checks (Vibe plugin loading, Cursor, Antigravity)
   and one live ASR transcription on a machine with ffmpeg installed.
3. Tighten the two low-severity soft spots found in R2-M6: guard
   `vitools bump`'s file reads against OSError, and make a client version
   mismatch a `fail` (not "not available") in `vitools clients`.
4. Measure Linux installed size (Docker or a Linux runner) and true
   cold-cache startup; record both in `docs/decisions.md`.
5. Exercise `release.yml` end-to-end on the first real tag and attach the
   SBOM to the release notes; consider a minimum-supported-version note for
   OpenCode in `docs/install.md`.
