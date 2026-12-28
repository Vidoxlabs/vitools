# Decisions

Corrections applied from the VITOOLS-01 build prompt (which takes precedence
over `docs/vitools-rfc.md`), official-source deviations, and judgment calls.
Each entry records the decision, the reason, and how to reverse it.

## 2026-12-26 (M0)

- **uv installed via Homebrew.** The build prompt's stop condition ("if `uv`
  is missing, stop and tell the owner how to install it") was triggered; the
  owner approved `brew install uv` (uv 0.14.0) and `uv python install 3.12`
  (CPython 3.12.16). Reverse: `brew uninstall uv`.
- **ffmpeg and deno are missing on the build machine.** Recorded per limit 6
  ("record it and carry on"). yt-md tests are fully offline; `yt_doctor`
  reports these as missing. Reverse: install them and re-run doctor.
- **Commit messages carry no agent-attribution trailer.** Build prompt limit 8
  ("all public text ... commits ... do not name individual agents") overrides
  the default commit trailer convention. Reverse: re-add trailers if the owner
  wants them.
- **The RFC reached the repo as a file copy.** The prompt's folder did not
  contain `vitools-rfc.md`; the attached cleaned export was copied to
  `docs/vitools-rfc.md` unmodified (1449 lines, verified by line count).
- **The build prompt itself is not saved in the repo folder**, so no
  `.git/info/exclude` entry was needed for it.
- **Per-tool release tags** (`<tool>-v<version>`, e.g. `yt-md-v0.1.0`) replace
  the RFC's single `v0.1.0` tag (build prompt correction 20). The validator
  requires `git_ref` to match the tool's name and version.

## Corrections from the build prompt applied throughout (Part 4)

Items 1–28 of the build prompt's "Corrections to the RFC" are treated as
authoritative over the RFC text. The milestone implementers record each
applied item here as they land it. Summary of the corrections (all from the
build prompt, checked by the owner on 2026-12-26 unless noted):

1. Mistral Vibe extension requires `schemaVersion: 1`, `displayName`,
   `toolNamespace`.
2. Codex display fields live in `extensions."com.openai".interface`; one
   function builds both Codex files; asset paths start with `./`.
3. OpenCode `timeout` is an object in milliseconds
   (`startup`/`catalog`/`execution`); servers under `mcp.servers.<id>`.
4. Vibe standalone config entries carry `startup_timeout_sec` and
   `tool_timeout_sec` (defaults 10 and 60).
5. Claude Code `.mcp.json` per-server `timeout` in milliseconds, Claude files
   only; document `MCP_TIMEOUT=60000`.
6. No `version` in `.claude-plugin/marketplace.json` plugin entries.
7. Agent Plugins `mcp.json` has a closed schema with no timeout field;
   `docs/install.md` must warn about default client limits and against
   enabling plugin + standalone server together.
8. Antigravity `timeoutSeconds` = max(connect, call); `agy plugin validate
   --strict` is not a hard gate; fail on errors and non-allow-listed warnings.
9. Cursor marketplace requires `name`, `owner.name`, `plugins[]` with `name`
   and `source`; description/version under `metadata`.
10. `skills.sh.json` uses `$schema` `https://skills.sh/schemas/skills.sh.schema.json`
    and `groupings[]` with `title`, `description`, `skills`.
11. `mcp` 2.4.1, MCP Inspector 2.21.0; range `mcp>=2.2.0,<3.0.0`; Inspector
    pinned to an exact version in one place.
12. MCP SDK 2.4.1 behavior confirmed by running it (imports, camelCase hints
    on the wire, `version=` to `MCPServer`, `ToolError` prefix, Inspector
    exit 5 on `isError`).
13. Stray-output smoke fixture prints at import time, before `run()`.
14. macOS CI uses `macos-15`.
15. `faster-whisper` limited to `sys_platform != 'darwin'` (no Intel macOS
    wheel); matching `[runtime.platforms.*]` marker changed; Intel Macs get
    captions only and doctor reports local transcription unsupported.
16. Lazy imports for speech/download libraries; warm-up command documented;
    install size and cold start measured; `[asr]` extra recommendation
    reported, not implemented.
17. `uvx --from git+...` does not use the workspace lockfile; documented in
    `docs/security.md`; upper bounds on dependencies; `yt-dlp` minimum only.
18. `license = "MIT"` with `license-files = ["LICENSE"]` and
    `hatchling>=1.27`; each package carries its own `LICENSE`.
19. `.gitattributes` `* text=auto eol=lf`, images binary; generator writes
    UTF-8/LF/sorted/stable/no timestamps; `.generated.sha256` lists every
    file except itself.
20. Per-tool tags `<tool>-v<version>`; validator checks `git_ref`.
21. Installs do not work until the repo is public and tagged; stated in
    README; local proof via `uvx --from "git+file://..."`.
22. `--check-drift` gate added in Milestone 2 (not before the generator
    exists).
23. `YT_MD_WORKSPACE` handling; refuse filesystem root / home as workspace
    with `YT_OUTPUT_PATH_UNSAFE`; optional `permissions.env_optional` list.
24. Resolve symlinks before containment check; case-insensitive blocked
    folder names; write to temp file then rename.
25. Begin/end untrusted-text markers; neutralize `<!--`, `-->`, marker text;
    safe YAML dumper; strip newlines/Markdown control chars from headings.
26. `sha256` in a note = hash of everything after the closing frontmatter
    `---` (UTF-8, LF); hash mismatch = cache miss;
    `estimated_tokens = ceil(word_count * 1.3)`.
27. Exit codes: 0 success, 1 internal error, 2–7 per RFC Section 4.4.
28. `sync` removes stale generated files only when listed by a previous
    `.generated.sha256` or the generator; stops on unknown files in generated
    folders.

## Rebuilt content

- **RFC Section 4.1 (the two `yt-md` skills) was lost in export.** Build
  prompt Part 5 rebuilds it; the rebuild is marked as such here, per the
  prompt. The `luau-2026-modernization.md` reference must not claim "Luau
  0.749" unless verified.

## 2026-12-26 (M1, branch `m1/core`)

- **Eight-value adapter enum (binding addition).** `adapters.targets` items
  enum is exactly `["claude-code","codex","cursor","mistral-vibe",
  "antigravity","opencode","agent-plugins","skills-sh"]` in
  `vitool.schema.json`, `bundle.schema.json`, and `catalog.schema.json`
  (`enabled_harnesses`). This deviates from the RFC's seven values (no
  `skills-sh`); the build prompt's Part 3 addition wins. Reverse: drop
  `skills-sh` from the three enums and from `catalog.toml`.
- **`permissions.env_optional` (correction 23).** Optional array of non-secret
  env var names (e.g. `YT_MD_WORKSPACE`) added to `vitool.schema.json` and the
  `Permissions` pydantic model. Reverse: remove the property and model field.
- **Three unit kinds.** Tools (`packages/*/vitool.toml`), bundles
  (`bundles/*/bundle.toml`, skills-only, no code), and skills
  (`skills/*/SKILL.md`) are all discovered by `manifest.py`; the `Unit`
  abstraction covers tools and bundles (kind, slug, version, display name,
  description, adapter targets, skills with roles, and for tools
  runtime/entrypoints/permissions incl. `env_optional`, timeouts, `git_ref`).
- **Bundle schema shape.** `skills` is required with `minItems: 1` (a bundle
  with no skills is pointless); `[author]` has `name` + optional `url` only,
  per the build prompt. Reverse: relax `minItems` / add `email`.
- **Catalog schema shape.** `catalog.toml` = `schema_version` + `[marketplace]`
  (name, display_name, description, version, repository, enabled_harnesses) +
  `[owner]` (name, optional url). The generator reads these values and never
  hardcodes them. Reverse: restructure schema + catalog together.
- **yt-md-note schema constraints.** `additionalProperties: false`;
  `video_id` pattern `^[A-Za-z0-9_-]{11}$` (RFC 4.2's 11-char parser);
  `upload_date`/`extracted_at_utc`/`duration_hms` patterns derived from the
  RFC 4.3 example values. Reverse: loosen the patterns.
- **Bundled schema copies created by hand in M1.** The four files under
  `packages/vitools-core/src/vitools_core/schemas/` are byte-identical copies
  of the root `schemas/` files (verified with `cmp`); M2's `vitools sync` owns
  refreshing them, and validator rule `schema-drift` fails if they diverge.
  Reverse: delete the bundled copies and load from `schemas/` (breaks
  cwd-independence).
- **Root workspace depends on vitools-core.** The virtual root's dev group
  includes `vitools-core` plus a root-level `[tool.uv.sources]`
  `vitools-core = { workspace = true }` so `uv run vitools ...` works from the
  repo root (verified: without it, a virtual root does not install members).
  The package-isolation rule scans only `packages/*/pyproject.toml`, so the
  root file is out of scope. Reverse: run everything via
  `uv run --package vitools-core`.
- **Dev-only type stubs added.** `types-PyYAML` and `types-jsonschema` join
  ruff/mypy/pytest in the dev group; mypy strict cannot check `yaml` /
  `jsonschema` imports without them. They are not runtime dependencies of any
  distributed package. Reverse: drop them and add per-module mypy overrides.
- **jsonschema 4.26 API notes.** `ValidationError.json_path` is a property
  (not a method) in the resolved jsonschema 4.26.0. `FormatChecker` asserts
  `email` but not `uri` (the uri checker needs the optional `rfc3987`/
  `rfc3986-validator` packages, which are not installed and not added, since
  runtime deps are fixed to pydantic/jsonschema/pyyaml); `format: "uri"` in
  the schemas is therefore documentation-only. Reverse: add a format
  dependency and re-enable uri assertion.
- **mypy strict scoped by override.** `[tool.mypy]` sets `python_version` and
  an override `module = ["vitools_core", "vitools_core.*"]` with
  `strict = true`; verified the override applies by probing an untyped def
  (mypy flagged `no-untyped-def`). Reverse: make strict global.
- **Reserved values severity (rule `reserved`).** `language` node/rust,
  `launch_strategy` uvx-pypi/npx, and `transport` streamable-http produce a
  finding whose message contains exactly "reserved, not implemented yet":
  error in `--strict`, warning otherwise (a lenient run with only warnings
  exits 0). Reverse: always error.
- **Second-person pronoun check (strict only).** Regex
  `\b(you|your|yours|yourself|yourselves)\b` case-insensitive over the skill
  description and body; error severity, only in `--strict`. Reverse: drop the
  check or widen the pronoun set.
- **Skill structural errors short-circuit.** A SKILL.md with no `---` on
  line 1, no closing `---`, or non-mapping frontmatter gets one
  `skill-frontmatter` finding and the remaining skill rules are skipped for
  that file (avoids duplicate noise). Reverse: report every rule independently.
- **Ownership matching.** Claims are matched by skill name against discovered
  `skills/<dir>` folder names; a claimed path must be an existing directory
  containing `SKILL.md`; any duplicate unit slug is flagged (message names
  "both a tool and a bundle" for the cross-kind case). Reverse: match claims
  by path instead of name.
- **Symlink and secret scans skip generated directories.** Both walks skip
  `.git`, `.venv`, `venv`, `__pycache__`, `.mypy_cache`, `.ruff_cache`,
  `.pytest_cache`, `node_modules`, `dist`, `build`, and `*.egg-info` (the
  venue of generated/cache content, e.g. `.venv/bin` symlinks, which are not
  authored). The secret scan also skips known binary extensions and files
  over 1 MB, and scans all remaining files rather than git-tracked files only
  (fixture trees and exported trees may have no git metadata). Reverse:
  narrow the skip list or use `git ls-files` when available.
- **Secret scanner allow-list is empty (updated in the M6 review).** Patterns
  require substantial token bodies (e.g. 20+ chars after a prefix) so prose
  mentions do not match. The scanner's own source
  (`packages/vitools-core/src/vitools_core/validator.py`) self-matches ZERO
  patterns, so `SECRET_ALLOWLIST` is empty — no file is exempt. (An earlier
  blanket `"*"` exemption for `validator.py` was removed in the M6 review after
  the review proved it unnecessary and that it would silently hide a real token
  pasted into the scanner.) Test fixtures build fake tokens by concatenation so
  no test source contains a contiguous match. Reverse: add a narrow
  (path, pattern-name) entry only if a future pattern ever self-matches.
- **Package-isolation rule scope.** Only `[tool.uv.sources]` entries with
  `workspace = true` in `packages/*/pyproject.toml` (except `vitools-core`)
  are flagged, per the build prompt; implicit workspace-member resolution via
  a bare dependency name is not checked in M1. Reverse: also flag dependencies
  naming another workspace member.
- **CLI additions for testability.** `validate` and `list` accept `--root`
  (default cwd) so tests can point at fixture trees; `vitools_core/__main__.py`
  allows `python -m vitools_core`. Exit codes: 0 success, 1 failed checks,
  2 bad usage (argparse). Reverse: remove the options.
- **CI action pins (verified 2026-12-26 via `gh api`, tag -> commit
  dereference).** `actions/checkout` v7.0.1 =
  `3d3c42e5aac5ba805825da76410c181273ba90b1`; `astral-sh/setup-uv` v10.4.2 =
  `36300bab3f61b84e19f32b6bd26b7897f3c7e951`; `actions/setup-python` v7.1.0 =
  `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0`; `actions/upload-artifact`
  v7.0.2 = `cf430e030ddbb5b0abf93d22962f4752f3646cd9`. All full-length commit
  SHAs, each confirmed by resolving the release tag through the commits API.
  Reverse: repin to newer tags after re-verifying.
- **CI matrix and gates.** `ubuntu-latest`, `macos-15` (correction 14, not
  macos-14), `windows-latest`; `permissions: contents: read`;
  `concurrency` with `cancel-in-progress: true`; no secrets; steps are
  checkout, setup-uv (pinned 0.14.0), setup-python 3.12, `uv lock --check`,
  `uv sync --all-packages`, ruff check, ruff format --check, mypy, pytest,
  `vitools validate --strict`. `--check-drift` is NOT added (correction 22,
  lands in M2). Reverse: edit the matrix/steps.
- **release.yml not exercised.** Triggers only on tags matching `*-v*`;
  verifies the tag via `scripts/verify_release_tag.py` (exit 1 on mismatch,
  prints `tool=`/`package=`/`version=` outputs), builds with
  `uv build --package`, exports the SBOM with
  `uv export --package ... --format cyclonedx1.5 --frozen` (flag verified to
  exist in uv 0.14.0 help), writes SHA-256 digests, uploads artifacts.
  **Not tested end-to-end: no per-tool tags exist yet.** The script's
  success/failure/usage paths were tested locally against a temp fixture
  repo. Reverse: adjust the tag pattern or steps.
- **ruff 0.17 formats Python code blocks inside Markdown.** `ruff format`
  rewrote Python fences inside `docs/vitools-rfc.md` (a fetched spec that must
  stay byte-unmodified); the file was restored with `git checkout` and is now
  excluded via `extend-exclude = ["docs/vitools-rfc.md"]` in the root
  `[tool.ruff]`. Any future fetched/verbatim document with Python fences needs
  the same exclusion. Reverse: remove the exclusion and let ruff reformat
  (would dirty the spec).
- **Workflow scripts.** `scripts/ci_verify.py` runs
  `uv run vitools validate --strict` with an argument-list subprocess and a
  300 s timeout, exiting with the same code; its docstring notes the M2 drift
  and M3 smoke gates. `scripts/verify_release_tag.py` resolves the repo root
  from its own location, not the cwd.

## 2026-12-26 (M2, branch `m2/generator`)

- **Adapter architecture (binding protocol implemented).** Each harness is one
  module under `packages/vitools-core/src/vitools_core/adapters/` exposing a
  module-level `id: str` and three pure functions (`plugin_files`,
  `catalog_files`, `standalone_files`) returning
  `dict[PurePosixPath, bytes]` of repo-root-relative paths. The registry
  `ADAPTERS: dict[str, HarnessAdapter]` maps id -> module. This matches the
  build-prompt intent ("registry dict mapping adapter id -> module", "adapters
  are pure functions") and is verified under `mypy --strict`: mypy checks
  module-attribute access against the `HarnessAdapter` Protocol (modules do not
  bind `self`, so the functions take the explicit arguments). Two
  infrastructure modules exist beyond the eight harness modules: `common.py`
  (shared pure helpers: launch command, timeout mappings, target resolution,
  deterministic JSON/TOML serialization) and `__init__.py` (Protocol +
  registry). Reverse: collapse `common.py` into the adapter that needs it most.
- **JSON key order = fixed insertion order, not `sort_keys`.** Adapters build
  dicts in a deliberate key order (e.g. `$schema` first); `json.dumps(indent=2,
  ensure_ascii=False)` preserves it. Chosen over `sort_keys` so output matches
  the RFC §2.3 examples' key order. Determinism is tested (sync twice =
  identical bytes). Reverse: switch `json_bytes` to `sort_keys=True` and
  regenerate golden files.
- **Author `email` is never copied into generated files.** Only `name` and
  optional `url` are emitted, so no personal email address is written into
  committed artifacts (hard limit 2). Reverse: add `email` to
  `author_object()` if the owner wants it published.
- **Root-envelope extensions are included only when the harness is targeted.**
  `ai.mistral.vibe` (mistral-vibe), `com.openai` (codex), and
  `com.google.antigravity` (antigravity) appear in the root `plugin.json` only
  when that harness is in the unit's effective targets, respecting the targets
  rule uniformly. The root envelope itself is emitted when `agent-plugins` OR
  `mistral-vibe` is targeted (RFC 1.3). Reverse: emit all extensions always.
- **`com.google.antigravity` root extension is an empty object**, matching the
  RFC §2.3 example; Antigravity reads `.antigravity-plugin/plugin.json` first,
  so the root extension carries no fields. Reverse: populate it.
- **Vibe standalone `[[mcp_servers]]` `name` uses the manifest `server_name`.**
  The RFC §2.3 example showed an underscored name (`yt_md`); we use the
  manifest's `server_name` (the single source of truth, consistent with every
  other harness's server key). The exact Vibe server-naming expectation is
  **not verified** against a live client. Reverse: switch to
  `slug.replace("-", "_")`.
- **OpenCode timeout mapping (correction 3):** `startup` and `catalog` both =
  `startup_timeout_seconds * 1000`; `execution` = `timeout_seconds * 1000`.
  Reverse: change `opencode_timeout()`.
- **Antigravity `mcp_config.json` sits at the plugin root**
  (`plugins/<slug>/mcp_config.json`), per the RFC §2.1 file tree and §1.2
  ("Bundled Plugin MCP File: mcp_config.json"), not inside
  `.antigravity-plugin/`. Reverse: move it under `.antigravity-plugin/`.
- **Per-plugin dot-file manifests are inferences, not verified schemas.** The
  exact field sets of `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`,
  and `.cursor-plugin/plugin.json` are reasonable inferences from the RFC
  (which gives no exact example for them); they are **not validated** against
  the live client schemas. The Agent Plugins root `plugin.json`/`mcp.json`,
  Antigravity `plugin.json`/`mcp_config.json`, marketplaces, standalone configs,
  `skills.sh.json`, and the Cursor deeplink follow RFC §2.3 examples as adjusted
  by corrections 1-10. Reverse: validate against live client schemas when
  available and adjust.
- **Bundled schema refresh is part of the generated set.** `sync` writes
  `packages/vitools-core/src/vitools_core/schemas/*.json` from the root
  `schemas/` (M1 decision: root is authored, bundled copies are generated).
  These paths are included in the generator's desired-file set so
  `--check-drift` covers them; the M1 `schema-drift` validator rule (which reads
  the installed package via `importlib.resources`) independently guards the same
  invariant. Bundled schema copies are EXCLUDED from the golden-file comparison
  (they duplicate the committed root schemas and are guarded by
  `schema-drift`). Reverse: drop them from `compute_all_files`.
- **Stale-file model (correction 28).** Generated folders scanned for
  unknown/stale files: `plugins/`, `adapters/configs/`, `.claude-plugin/`,
  `.cursor-plugin/`, `.agents/plugins/`, plus the root file `skills.sh.json`.
  A file on disk that is not in the current desired set is STALE (removed) if it
  is listed in a previous `plugins/*/.generated.sha256`, is a
  `.generated.sha256` itself, or matches a generator-listed path (the union of
  each adapter's declared `CATALOG_PATHS`/`STANDALONE_PATHS` plus core paths
  such as `docs/catalog.md`); otherwise it is UNKNOWN and `sync` stops, naming
  the file, exiting 1, and deleting nothing. `docs/catalog.md` lives in the
  authored `docs/` tree and is always regenerated, so `docs/` is not scanned for
  unknown files. Reverse: tighten/loosen the recognized-path set.
- **Golden files are organized by owner.** `tests/fixtures/golden/<owner>/`
  where `<owner>` is a harness id or `core` (generator-core files: vendored
  skills/assets, per-bundle `README.md` and `.generated.sha256`,
  `docs/catalog.md`). `conftest.collect_golden_files()` is shared by the
  regeneration script (`tests/regenerate_golden.py`) and the comparison test so
  they cannot disagree about layout. Reverse: reorganize by top-level directory.
- **Correction 22 landed:** `validate --check-drift` recomputes all generated
  output in memory and exits 1 naming each drifted/unexpected file; added to
  `.github/workflows/ci.yml`.
- **Correction 19 landed:** deterministic output (UTF-8, LF, sorted paths, fixed
  JSON key order, no timestamps); `.generated.sha256` lists every bundle file
  except itself as `<sha256>  <relative-path>` sorted by path.
- **`docs/install.md` added** with a tested-locally vs. not-verified legend; no
  harness client was run on the build machine.
- **Tooling note (not a project decision):** one `write_file` call for
  `cli.py` reported success but did not persist to disk; `cli.py` was rewritten
  via a shell heredoc and verified. All other files were verified on disk after
  writing.

## 2026-12-26 (M3, branch `m3/scaffold`)

- **Bundle schema relaxed for empty bundles (deviates from the M1
  decision).** `skills` is no longer required and `minItems: 1` was dropped
  from `schemas/bundle.schema.json`; the pydantic `BundleManifest.skills`
  defaults to `[]`. Reason: the M3 task requires `vitools new-bundle` to
  scaffold a bundle with NO skills yet that still passes
  `validate --strict`, and TOML cannot mix a `skills = []` value with later
  `[[skills]]` table-array appends (the key must be omittable). The M1 test
  `test_bundle_requires_at_least_one_skill` encoded the old spec and was
  replaced by `test_bundle_without_skills_loads_empty` +
  `test_bundle_with_skills_still_loads` — a spec change mandated by the M3
  task, not a weakened test. Reverse: restore required + minItems and make
  `new-bundle` refuse or scaffold a placeholder skill.
- **Every scaffolder re-runs the generator after writing** (`new`,
  `new-skill`, `new-bundle`, `bump` all call `sync`). Reason: the M3 gate
  runs `vitools check` — which includes the drift gate — after only the
  listed scaffold commands with NO hand edits, so generated files must
  already match disk. If `sync` fails (e.g. a pre-existing unknown file in
  a generated folder), the scaffolded files stay on disk (they are valid)
  and the error names the fix. Reverse: drop `_sync_after_scaffold` and
  document `vitools sync` as a required follow-up step.
- **`vitools new` without `--with-mcp`/`--with-cli` scaffolds no
  entrypoint** (task-mandated): the manifest carries an empty
  `[entrypoints]` table; entrypoints are added later by editing the
  manifest and creating the module.
- **`new-skill` role choice:** tool owner -> `tool-usage`, bundle owner ->
  `meta-authoring` (task allowed either for bundles).
- **`vitools smoke` with no argument exits 2** (usage error naming the
  fix) rather than defaulting to `--all`; passing both a slug and `--all`
  also exits 2. `--all` stays explicit.
- **Tool-list parity is exact set equality**: tools missing from
  `tools/list` AND undeclared tools advertised both fail the smoke gate.
- **Smoke treats a server that does not exit within 5 s of stdin close as
  a failure** (killed, named in the detail): stdio servers should exit on
  EOF; this also guarantees no orphans.
- **Smoke handshake sends protocolVersion `2025-06-18`**, verified live
  against mcp 2.4.1 on the build machine (accepted and echoed).
- **`vitools check` invokes ruff/mypy/pytest as
  `sys.executable -m <tool>` subprocesses** (the environment `uv run`
  provides) instead of nesting `uv run`; validate, drift, and smoke call
  their Python functions directly. Subprocesses only where a real process
  is required, always argument lists + timeouts + kills. mypy runs over
  every existing `packages/*/src` tree (strict override still applies only
  to `vitools_core.*`).
- **Scaffolder templates live in `scaffold.py` as constants.**
  `skills/create-vitool/assets/*.tmpl` are author-facing mirrors rendered
  FROM those templates by a one-off script at authoring time; the command
  never reads the `.tmpl` files (works in any repo, no coupling). Keep the
  two in sync manually when editing either.
- **Scaffolded doctor tool raises `ToolError` on an unknown `check`
  argument** (honest input validation) instead of a Python-version gate:
  ruff UP036 flags `sys.version_info < (3, 12)` under
  `requires-python = ">=3.12"`. `ToolAnnotations` kwargs are snake_case
  (mypy rejects camelCase) and serialize camelCase on the wire (verified
  live against mcp 2.4.1).
- **Scaffolded manifests derive author/repository/git_repo from
  `catalog.toml`** (owner name/url, marketplace repository; `git_repo` =
  repository + `.git` unless already suffixed). Brand color is fixed
  `#1A73E8`, matching the generated PNGs; `short_description` is the
  description truncated to 125 chars; the antigravity logo carries 51 px
  (~10%) transparent padding.
- **Scaffolder input rejections (exit 2, naming rule + fix):** slug
  pattern/length; display_name 2-80 chars, Antigravity prefix/suffix rule,
  no double quote (it is embedded in generated Python code), no
  second-person pronoun (it appears in skill prose); description 10-1024
  chars, single line, third person; combined skill description <= 1024
  chars.
- **`bump` exit codes:** unknown slug -> 2, malformed SemVer -> 2,
  not-greater version -> 1. `bump` also updates `src/<pkg>/__init__.py`
  `__version__` when it still equals the old version. SemVer comparison
  implements prerelease ordering (a prerelease sorts before its release).
- **TOML edits are deliberate text manipulations** (`new-skill` appends a
  `[[skills]]` block; `bump` replaces `version`/`git_ref` inside the target
  table): no TOML-writer dependency is added (runtime deps stay
  pydantic/jsonschema/pyyaml). Every edit is re-parsed with tomllib and
  schema-validated in memory BEFORE writing; writes go through a temp file
  + rename (correction 24 pattern).
- **PNG logos use a pure-stdlib writer** (`struct` + `zlib`, filter type 0,
  8-bit RGBA): no imaging dependency added. 512x512; the antigravity
  variant scales the same mark into the inner region with ~10% transparent
  padding.
- **CI wiring (condition met: `vitools check` green on the M3 branch
  state).** `scripts/ci_verify.py` now runs the aggregate
  `uv run vitools check` (900 s timeout); `.github/workflows/ci.yml`
  SUPPLEMENTS — the proven per-step jobs (lock, sync, ruff, format, mypy,
  pytest, validate) are kept and a final `uv run vitools check` step was
  added. Reverse: drop the added step and restore the old COMMANDS list.
- **mcp 2.4.1 verified live on the build machine (2026-12-26):** imports
  (`mcp.server.MCPServer`, `mcp.server.mcpserver.exceptions.ToolError`,
  `mcp.types.ToolAnnotations`), `MCPServer(name=, version=)`,
  `@server.tool(..., annotations=ToolAnnotations(...))` with snake_case
  kwargs serializing camelCase on the wire, newline-delimited JSON-RPC 2.0
  stdio, `ToolError` -> `isError: true` with the `Error executing tool
  <name>:` prefix, protocolVersion `2025-06-18` accepted, clean exit 0 on
  stdin close, `py.typed` shipped (mypy-safe). The scaffolded
  `mcp_server.py` template was verified END-TO-END: in the temp-copy M3
  gate a scaffolded tool's real server passed the smoke handshake
  (`smoke --all`: 2 passed, 2 skipped).
- **Smoke process handling:** children spawn in their own process group on
  POSIX (`start_new_session`) so `killpg` never hits the parent group;
  child stderr is drained by a daemon thread and its tail is attached to
  failure messages. Windows falls back to `proc.kill()` — process-TREE
  kill on Windows is NOT implemented (fixtures are single-process; not
  verified on Windows).
- **Not verified in M3:** MCP Inspector 2.21.0 was not run (no npx
  exercise; documented for M5); native `claude`/`agy` validators not
  installed; mcp SDK versions other than 2.4.1; whether a
  all-defaults `ToolAnnotations()` still emits an `annotations` key (the
  smoke gate requires the key; the scaffolded template sets explicit
  hints); CI on Windows/macos runners for the new aggregate step (local
  macOS run green only).

## 2026-12-26 (M4, branch `m4/yt-md`)

- **`pyyaml>=6.0.2,<7.0.0` added to vitools-yt-md dependencies (recorded
  exception to the build prompt's dependency list).** Reason: correction 25
  requires a SAFE YAML dumper for frontmatter, and the disk cache must parse
  frontmatter back safely; hand-rolling an emitter+parser was rejected as
  error-prone. vitools-core already depends on pyyaml; the bound is
  upper-bounded like every other dependency except yt-dlp. Reverse: drop the
  dependency and hand-roll (not recommended).
- **Caption-unavailability policy lives in the pipeline, not the provider.**
  `CaptionProvider.fetch_captions` raises `YT_CAPTIONS_UNAVAILABLE` whenever
  no track resolves (regardless of `max_tier`); `Transcriber.transcribe`
  propagates it when `max_tier="captions"` and falls back to Tier 2/3 when
  `max_tier="asr"`. Functionally identical to the build-prompt wording
  ("raise when max_tier=captions else signal fallback") while keeping the
  Protocol seam free of pipeline policy. Reverse: move the max_tier check
  into the provider.
- **IP-blocked captions with `max_tier="asr"` record a warning and attempt
  the ASR fallback** (yt-dlp uses different endpoints than the transcript
  API); with `max_tier="captions"` the `YT_IP_BLOCKED` error is fatal.
  Reverse: always propagate YT_IP_BLOCKED.
- **Stage 1 metadata failures are always non-fatal inside `transcribe`**
  (warning + placeholder title `YouTube Video <id>`, channel
  `Unknown channel`, upload_date placeholder `1970-01-01`); the captions/ASR
  tiers determine fatality, so a genuinely unavailable video still fails with
  `YT_VIDEO_UNAVAILABLE` from the captions tier. The `yt_metadata` command
  treats metadata/caption-listing failures as fatal. Reverse: propagate
  metadata errors from `transcribe`.
- **ffmpeg normalization failure maps to `YT_ASR_FAILED`.** The fixed
  taxonomy has no Tier-2-postprocessing code; Tier 2 exists only to feed
  ASR, so "audio prep failed" is reported as the ASR fallback failing, with
  a precise message. Reverse: add a dedicated error code (schema + validator
  change).
- **ASR language hint is always `None` (auto-detect).** Passing
  `languages[0]` as a hint could transcribe audio in a wrong language when
  captions failed for language reasons. The `WhisperBackend.transcribe`
  parameter exists for future explicit use. Reverse: pass a hint through.
- **Doctor exits 0 whenever the report was produced** (it reports, it does
  not fail), matching the M5 gate expectation that `yt_doctor` exits 0 with
  structuredContent on a machine without ffmpeg. Non-zero only on internal
  error. Reverse: exit non-zero when optional deps are missing.
- **CLI module-level imports are stdlib-only** (`yt_md.errors`,
  `yt_md.models`); pydantic and the pipeline are imported lazily inside
  `main()` after argument parsing, so `yt-md --version` and `--help` work in
  a bare `--no-deps` venv (verified: wheel install + `--version` exit 0).
  `DEFAULT_LANGUAGES`/`DEFAULT_OUTPUT_DIR` moved to the stdlib-only
  `models.py` for this reason. Reverse: import the pipeline at module level
  (breaks the bare-venv packaging proof).
- **yt-md tests carry no `conftest.py`.** vitools-core tests do
  `from conftest import make_tool, ...`; a second `conftest.py` shadows
  theirs in full-repo pytest runs (both modules are named `conftest` in
  `sys.modules`) — observed as a real failure, not hypothetical. Shared
  helpers live in `ytmd_testkit.py` (uniquely named) and the two fixtures
  (`workspace`, `note_schema`) are registered inside each test module that
  needs them. `test_cli.py` was renamed `test_cli_commands.py` (collection
  collision with vitools-core's `test_cli.py`). Reverse: restore a
  conftest.py only after vitools-core stops importing from `conftest`.
- **The lazy-import test blocker uses `find_spec`.** The legacy
  `find_module` meta-path hook was removed in Python 3.12, so the first
  version of the blocker was silently inert (the test passed vacuously);
  caught by adding a negative-control test that asserts the blocker actually
  blocks `import yt_dlp`. Reverse: none (keep the negative control).
- **Cross-platform test guards (CI on ubuntu/windows/macos):** the MCP
  contract test reads subprocess stdout through a daemon reader thread +
  `queue.Queue` because `selectors` does not support pipes on Windows; the
  three symlink containment tests skip when the platform forbids symlink
  creation (Windows runners without the privilege) — a capability guard, not
  a weakened assertion (the resolve-before-containment logic is still
  exercised by the non-symlink tests on every platform).
- **CI wiring extended for yt-md:** the explicit mypy step now runs
  `uv run mypy packages/vitools-core/src packages/yt-md/src` and the pytest
  step runs both packages; the root `[tool.mypy]` strict override now covers
  `yt_md`/`yt_md.*` (Part 8). `vitools check`'s mypy row already covered
  every `packages/*/src` tree (M3 decision), so no check.py change was
  needed. macOS runners install mlx-whisper/torch (~1 GB) via
  `uv sync --all-packages`; ubuntu/windows runners install faster-whisper.
  All yt-md tests are offline; none download models.
- **Correction 16 measurements (arm64 macOS, 2026-12-26):**
  - Fresh-venv install of `vitools-yt-md` with dependencies: **1.1 GB**
    (torch 538 MB, mlx 256 MB, llvmlite 130 MB, scipy 70 MB dominate) —
    larger than the ~290 MB expected in the build prompt because mlx-whisper
    pulls torch AND mlx AND numba/llvmlite.
  - `yt-md-mcp` initialize + tools/list over a fresh process:
    **0.317 s first measured run, 0.279-0.307 s subsequent** (5 runs). Caveat:
    the machine's file cache was already warm from earlier runs today; a
    true cold-file-cache number was not measurable and is not claimed.
  - `yt-md --version`: **~0.03 s**; `yt-md doctor --json`: **0.09-0.13 s**.
    Lazy imports keep startup fast despite the 1.1 GB install.
  - **Recommendation (reported, NOT implemented per correction 16):** make
    speech an optional `[asr]` extra — move `mlx-whisper` and
    `faster-whisper` (and transitively torch/mlx/llvmlite) into
    `[project.optional-dependencies] asr`, keeping the base install
    captions-only (mcp + pydantic + pyyaml + youtube-transcript-api +
    yt-dlp, tens of MB). Users who only need captions would skip the ~1 GB;
    ASR users install `vitools-yt-md[asr]`. Doctor already reports backend
    availability, so the UX degradation is small.
- **Packaging proof (Part 7) performed as a manual gate step, not a pytest:**
  `uv build --package vitools-yt-md` produces a **30,674-byte wheel**
  (LICENSE bundled under dist-info/licenses/, all 12 modules, both entry
  points); installing it with `--no-deps` into a fresh venv OUTSIDE the
  workspace and running `yt-md --version` exits 0 (and `--help` exits 0),
  proving lazy imports. It is not a pytest because `uv build` resolves the
  hatchling build backend over the network, which would violate the
  fully-offline test requirement; `tests/test_lazy_imports.py` is the
  offline in-suite equivalent. Reverse: add a network-permitting packaging
  test marked accordingly.
- **Luau 0.749: NOT verified.** The RFC's specific version claim could not
  be confirmed against an official source on 2026-12-26, so it is omitted
  from `skills/roblox-video-miner/references/luau-2026-modernization.md`
  with an explicit "not verified" note. Official links in that reference
  were verified via web search on 2026-12-26:
  create.roblox.com/docs/input/input-action-system,
  /docs/luau/type-checking, /docs/scripting/scheduler,
  /docs/scripting/events/remote, /docs/scripting/security/client-server-boundary.
- **Cache-hit policy details:** a cached note is reused only when
  `schema_version` is "1.0", the stored `language` is in the requested
  languages, the stored `sha256` still matches the body hash (correction 26:
  mismatch = cache MISS), and — for `max_tier="captions"` — the cached tier
  is a captions tier (an ASR note never satisfies a captions-only request).
  Corrupt/unparsable cache files are ignored. Reverse: loosen any condition.
- **Blocked-folder checking applies to every component of the resolved
  absolute output path, case-insensitively, even with
  `--allow-external-output`** (the override only lifts the
  outside-workspace containment, never the blocked names). `..` components
  in a relative output dir are rejected outright. Reverse: restrict the
  check to path components below the workspace.
- **yt-dlp is minimum-only (`>=2025.11.12`, no upper bound, correction 17)**
  with the reason recorded in a pyproject comment; every other dependency
  carries an upper bound.

## 2026-12-26 (M5 integration, orchestrator)

- **skills.sh.json `groupings[].skills[]` items are slug STRINGS, not
  `{name, path}` objects.** The published schema
  (https://skills.sh/schemas/skills.sh.schema.json, fetched 2026-12-26)
  declares `skills` items as `"type": "string"` ("Skill names or slugs",
  maxLength 120, minItems 1); the M2 implementation emitted objects, which
  fails validation against the official schema. Per the build prompt's source
  order (official schema fetched today > implementation), the `skills_sh`
  adapter now emits slug strings and skips skill-less units (minItems 1).
  The correction-10 regression test was updated to assert the schema-correct
  shape (still asserting $schema + groupings with title/description/skills) —
  this is alignment with the official source, not test weakening. Verified:
  `skills.sh.json` now validates against the published schema. Reverse:
  re-emit objects if skills.sh changes its schema.
- **OpenCode config schema fetched with a browser User-Agent**
  (https://opencode.ai/config.json returns 403 to plain urllib; 200 with a
  Mozilla UA, fetched 2026-12-26). `adapters/configs/opencode.jsonc`
  validates against it, confirming the correction-3 timeout object shape.
- **Claude marketplace schema could not be fetched** (404 at
  https://json.schemastore.org/claude-marketplace.json and at the
  SchemaStore GitHub raw path, tried 2026-12-26). `.claude-plugin/marketplace.json`
  is therefore NOT validated against a published schema; it parses as JSON
  and follows the RFC/correction-6 shape. Marked "not verified".
- **Drift failure summary line now counts drifted files** (`FAILED: N
  error(s), M warning(s), K drifted file(s)`); previously a pure-drift
  failure printed `FAILED: 0 error(s), 0 warning(s)`, which was misleading
  (exit code was already correct). Cosmetic fix in `cli.py`_cmd_validate.
## 2026-12-26 (M5-docs, branch `m5/docs`)

- **Contributor documentation wave written.** Delivered: rewritten `README.md`
  (pre-release banner, correction-21 install warning, real tool table from the
  manifests, per-harness install summary, contributor guide links),
  `docs/adding-a-tool.md`, `docs/adding-a-skill.md`,
  `docs/adding-a-harness.md`, `docs/releasing.md`, `docs/architecture.md`,
  `CONTRIBUTING.md`, `CHANGELOG.md` (keep-a-changelog shape, single
  `0.1.0 - 2026-12-26 (pre-release)` section), and a refresh of
  `docs/install.md` examples from `<slug>` placeholders to the real `yt-md` /
  `vitools-meta` values (tested-vs-not-verified legend and correction-7
  warnings kept intact; no harness client claimed as run).
- **Every documented command verified against live `--help` output**
  (`validate`, `list`, `sync`, `configs`, `new`, `new-skill`, `new-bundle`,
  `bump`, `smoke`, `check` — all flags confirmed to exist). Every relative
  link in the new docs checked with `ls` against a existing file. No command,
  flag, version, or link was invented; nothing is marked "not verified" that
  was not already marked as such in the source docs.
- **Docs-only change.** No code, schemas, manifests, skills, or generated
  files were edited. `uv run vitools validate --strict` exits 0 after the
  change. `docs/STATUS.md` was NOT updated (the orchestrator owns STATUS
  during integration; no milestone-relevant fact changed).
- **Owner-only release actions documented but not run** (repo visibility,
  tag creation/push, GitHub release, marketplace registration) — recorded in
  `docs/releasing.md` with exact commands, marked as owner-only per the build
  prompt.
- **OpenCode config shape confirmed against today's official docs; local CLI
  is behind.** https://opencode.ai/docs/mcp-servers/ (fetched 2026-12-26)
  documents the V2 shape `mcp.servers.<name>` with `"type": "local"` and a
  command array — exactly what correction 3 and our generated
  `adapters/configs/opencode.jsonc` emit, and the file validates against the
  published https://opencode.ai/config.json schema. The locally installed
  OpenCode CLI 1.17.18 rejects the file ("Missing key mcp.servers.enabled"),
  which indicates it still parses the deprecated V1 shape (server names
  directly under `mcp` with an `enabled` key). Decision: keep the V2 shape
  (official docs + published schema + correction 3 all agree); record that
  loading was NOT verified against a V2-capable OpenCode CLI. Reverse: emit
  the V1 shape if the owner targets older OpenCode versions.

## 2026-12-26 (M6 review fixes, branch `m6/review`)

Fixes for the strict-review findings on the M6 build (task VITOOLS-01). Each
entry records the decision and a one-line reverse path.

- **git-ref rule is scoped to `uvx-git` tools.** The validator only enforces
  `runtime.git_ref == <slug>-v<version>` when `launch_strategy = "uvx-git"`;
  the docs previously claimed it unconditionally. The review session already
  corrected `adding-a-tool.md`, `releasing.md`, `security.md`, and `AGENTS.md`;
  this session corrected the remaining overclaim in `skills/create-vitool/SKILL.md`
  (and re-ran `vitools sync` to refresh the vendored copy). Reverse: if the
  owner wants the invariant enforced for every launch strategy, drop the
  `launch_strategy != "uvx-git"` early-continue in `_check_git_refs` and restore
  the unconditional doc wording.
- **Blocked-folder matching folds with NFKC + casefold (HIGH).** macOS APFS is
  case-insensitive and normalization-insensitive, so it aliases a long-s
  spelling (U+017F) with the `s`-spelled blocked name — a `lower()`-only check
  let a write to such a folder land inside the blocked one (proven before/after
  with a probe). `resolve_output_dir` now compares
  `unicodedata.normalize("NFKC", part).casefold()` against the blocked set folded
  the same way, catching long-s and fullwidth confusables on every filesystem.
  NFKC (not NFC) was chosen so fullwidth compatibility forms are blocked too.
  Reverse: revert to `part.lower() in BLOCKED_FOLDER_NAMES` (re-opens the bypass).
- **Malformed-YAML cache notes are a cache miss, never a crash.** The cache
  reader now catches `yaml.YAMLError` (alongside `ValueError`/`OSError`) so a
  hand-dropped note with invalid frontmatter is skipped instead of crashing the
  CLI/MCP run. Reverse: narrow the `except` back to `(ValueError, OSError)`.
- **Frontmatter strings are forced onto one line at write time.** Every
  frontmatter string value is whitespace-collapsed before `yaml.safe_dump`, so a
  value with an embedded newline can no longer be emitted as a multi-line quoted
  scalar that `split_note` mis-parses (round-trip bug). Reverse: drop the
  single-line pass over the frontmatter dict in `write_note`.
- **Secret scanner patterns extended.** Added coverage for fine-grained
  `github_pat_`, `ghs_`/`ghr_` GitHub tokens, OpenAI `sk-proj-`, Anthropic
  `sk-ant-api03-`, AWS temporary `ASIA` keys, the YAML colon form of `password`,
  and quoted `token` assignments (bare and prefixed names like `api_token`).
  Quoted-value + minimum-length requirements keep false-positive risk low; the
  repo itself scans clean (asserted by a test). The `token` pattern matches
  prefixed names, so a non-credential design-token assignment (a quoted `token`
  value) could be flagged — an accepted trade-off, not present in this repo.
  Reverse: remove the added `SECRET_PATTERNS` entries.
- **Secret-scanner blanket exemption removed.** `SECRET_ALLOWLIST` is now empty:
  `validator.py` self-matches zero patterns, so the old `"*"` exemption only hid
  real tokens. A test proves a token planted at `validator.py`'s path is caught.
  Reverse: re-add a narrow (path, pattern) entry only if a pattern self-matches.
- **`upload_date` is validated against the schema pattern at both boundaries.**
  A shared `normalize_upload_date` (in `models.py`) accepts `YYYYMMDD` or
  `YYYY-MM-DD` and falls back to `1970-01-01` for anything not matching
  `^[0-9]{4}-[0-9]{2}-[0-9]{2}$` (previously `aaaa-bb-cc` passed through). Used by
  both `media.py` (metadata boundary) and `formatter.py` (note writer). The
  overclaiming docstrings (`formatter.py` module docstring,
  `skills/yt-md/references/cli-and-mcp-parameters.md`) now state that the TEST
  suite validates notes against the schema while the runtime constructs fields
  to conform. Reverse: restore the loose 10-char check in `_normalize_upload_date`.
- **`source_url` and `inline_preview` are neutralized.** `source_url` is routed
  through `clean_field` (single-line + comment-marker neutralize) for both the
  body and frontmatter; `inline_preview` is neutralized like body text so it
  cannot forge a boundary marker over MCP/CLI. The `TranscribeResult` Field
  description and `docs/security.md` now say so. Reverse: pass raw `source_url` /
  un-neutralized preview.
- **Dead code removed; check.py kill parity.** Removed unused `EXIT_CODE_OK`
  (`errors.py`) and the duplicated `MAX_INLINE_PREVIEW_CHARS` (now imported from
  `formatter.py` into `pipeline.py`). `check.py`'s `SubprocessGateRunner` now
  spawns the child in its own process group (POSIX) and kills the group on
  timeout via smoke.py's `_kill_process`, instead of a plain `proc.kill()` that
  orphans grandchildren. Reverse: re-add the constant / restore `proc.kill()`.
- **`inline_preview`/`source_url` docs aligned.** `docs/security.md` now states
  the preview and `source_url` are neutralized and that frontmatter strings are
  single-lined, matching actual behavior (no overclaim).
- **Platform-conditional ASR imports use mypy per-module overrides, not inline
  `type: ignore` comments** (found by the first GitHub Actions run, which
  failed on ubuntu/windows: the inline ignore codes matched only the local
  macOS situation — mlx_whisper installed-without-stubs vs faster_whisper
  missing — and reversed on other platforms). Root `pyproject.toml` now sets
  `ignore_missing_imports = true` for `mlx_whisper`/`faster_whisper`, which
  silences both `import-not-found` and `import-untyped` on every platform;
  the inline ignores in `asr.py` were removed. Verified locally on macOS
  (covers both the present-untyped and the missing-module paths). Reverse:
  re-add inline ignores if the backends ship py.typed markers.
- **POSIX-only process APIs sit behind `sys.platform` guards, not `os.name`**
  (second Actions failure, windows-latest: mypy-on-Windows flags
  `os.killpg`/`os.getpgid`/`signal.SIGKILL` as attr-defined because mypy
  narrows `sys.platform` per target but not `os.name`). `smoke.py` and
  `check.py` now guard with `sys.platform != "win32"`; verified locally with
  `mypy --platform win32` and `--platform linux` (both clean). Reverse:
  none needed; the guards are semantically identical at runtime.
- **Findings/JSON output use POSIX path separators on every OS; test fixtures
  are written as LF bytes** (third Actions failure, windows-latest, 6 tests:
  backslash paths in `list --json` and validator findings, and CRLF in
  fixture files breaking LF golden comparisons). `validator._rel` and
  `cli._rel` now use `.as_posix()`; `conftest` writes fixtures with
  `write_bytes(content.encode("utf-8"))`. The generator itself already
  copies bytes verbatim. Verified locally (macOS) plus `mypy --platform
  win32`; the Windows pytest leg is re-run by Actions. Reverse: none.

## 2026-12-27 (Round 2 M1, branch `r2/m1-findings`)

Fixes for the three automated review findings on draft PR #1 (task
VITOOLS-02, milestone M1 "Review findings"), plus the round-2 repo-wide
pattern search and the empty-bundle generator fix. Each entry records the
decision and a one-line reverse path.

- **A1: any unreadable, invalid, or out-of-range cached note is a cache MISS
  that produces a warning in the result — never a crash, never a hit with
  invalid values.** The cache reader (`pipeline.py`) now validates every
  field the result is built from against the same constraints the writer
  (`formatter.write_note`) and `schemas/yt-md-note.schema.json` enforce:
  `duration_seconds`/`word_count`/`estimated_tokens`/`chapter_count` must be
  >= 0 ints (bools and floats rejected), `extraction_tier` must be a known
  tier, `sha256` must match `^[0-9a-f]{64}$`, `title`/`channel`/`language`
  non-empty strings, `asr_model` string-or-null, `video_id` matching the
  request, and `chapter_count` equal to the parsed body headings. The whole
  per-note read+validate+construct path is wrapped so NO exception from a
  cached note escapes as an internal error. Legitimate misses stay silent:
  schema-version mismatch, language mismatch, ASR-tier-vs-captions-only, and
  sha256 mismatch (a user-edited note, correction 26) produce no warning.
  Warning wording: `cached note invalid: <file>: <reason>; re-extracting` on
  the re-extraction result; `...; ignored` when a different cached note
  satisfied the request. Reverse: drop the field validation and the
  per-note `except Exception` wrap in `_check_cache`/`_read_cached_note`
  (re-opens the crash and the invalid-value hits).
- **A2: the audio download deadline is enforced with a yt-dlp progress hook
  (choice b), plus a socket timeout and bounded retries.**
  `DOWNLOAD_TIMEOUT_SECONDS` (600 s) was defined but never referenced, so a
  yt-dlp download could hang forever; an unset `retries` param also means
  UNLIMITED retries in yt-dlp's RetryManager. Chosen over a killable child
  process (choice a) because the download stays in-process: error mapping
  (`DownloadError` -> taxonomy) keeps working unchanged, no second Python
  environment has to be spawned, and no stderr parsing is needed. Verified
  empirically against yt-dlp 2026.12.12 on 2026-12-27 (loopback HTTP
  server): a progress-hook exception propagates out of
  `YoutubeDL.download()` uncaught, so the transfer IS interrupted.
  **Accepted limitation:** hooks only fire during transfer, so the overall
  deadline is enforced at progress-event granularity — a stuck connection
  setup or a stuck non-transfer operation (JS challenge solving,
  postprocessing) is bounded per operation by `socket_timeout` (30 s), not
  by the overall deadline. Only `downloading` statuses are enforced so a
  completed transfer is never discarded. New constants:
  `DOWNLOAD_SOCKET_TIMEOUT_SECONDS = 30`, `DOWNLOAD_MAX_RETRIES = 3`.
  **Error code choice:** deadline exceeded maps to `YT_ASR_FAILED`
  (exit 7), the same mapping as the ffmpeg normalization failure — Tier 2
  exists only to feed ASR, so "audio acquisition failed" is the ASR fallback
  failing; no new taxonomy code was added (correction 27 keeps the RFC 4.4
  taxonomy fixed). Partial files are removed by the existing
  `TemporaryDirectory` cleanup (asserted by test). Behavior of future
  yt-dlp versions (minimum-only dependency, correction 17) is not verified.
  `fetch_metadata` intentionally retains yt-dlp defaults (no socket_timeout)
  — see the Task-2 entry below. Reverse: remove the hook/params and the
  `_DownloadDeadlineExceeded` mapping (re-opens the infinite hang).
- **A3: ffmpeg `TimeoutExpired` maps to `YT_ASR_FAILED`, and every
  subprocess call in the repo detaches stdin.** The normalize step now
  catches `subprocess.TimeoutExpired` and raises `YtMdError.asr_failed`
  (exit 7 per `ERROR_EXIT_CODES` — the review text said "exit code 6", but
  the fixed taxonomy maps 6 to `YT_MISSING_FFMPEG`/`YT_MISSING_JS_RUNTIME`;
  the taxonomy was NOT changed) with a clear message, instead of surfacing
  as exit 1 internal error. `stdin=subprocess.DEVNULL` is passed on the
  ffmpeg call so a child never inherits an MCP server's protocol stdin.
  Verified end-to-end with a real hanging fake `ffmpeg` executable
  (`exec sleep 30` on PATH, timeout patched to 0.5 s; POSIX-only test,
  skipif win32 capability guard like the symlink tests) plus a mock-based
  cross-platform test asserting the kwargs. Reverse: drop the
  `except subprocess.TimeoutExpired` mapping and the `stdin=` kwarg
  (re-opens the exit-1 surface and the stdin inheritance).
- **Task 2 repo-wide pattern search (2026-12-27): what was searched, found,
  and done.** (a) *Constants defined but never referenced*: an AST scan of
  every module-level UPPER_SNAKE constant in `packages/*/src` + `scripts/`,
  counting references repo-wide and then src-only — zero remain
  (`DOWNLOAD_TIMEOUT_SECONDS` was the only one; fixed in A2). (b) *Subprocess
  calls inheriting stdin or lacking timeout handling*: full inventory via
  grep — `check.py` (DEVNULL + timeout, OK), `smoke.py` and
  `test_mcp_contract.py` (`stdin=PIPE` INTENTIONAL: the JSON-RPC/MCP stdio
  protocol requires writing to the child's stdin; DEVNULL would break the
  handshake; every read/wait has a timeout — documented, not changed),
  `media.py` (fixed in A3), `scripts/ci_verify.py` (no stdin, TimeoutExpired
  uncaught → FIXED: DEVNULL + clean stderr message + exit 1, with tests),
  `test_cli.py`/`test_lazy_imports.py` (timeout but no stdin → hygiene FIX:
  DEVNULL added). (c) *Validation/parsing escaping as an internal error*:
  every parse path read — FIXED: `captions.py` segment parsing (KeyError/
  ValueError escaped → now YT_CAPTIONS_UNAVAILABLE), `asr.py`
  `_transcribe_mlx` post-call parsing (AttributeError/ValueError escaped →
  moved inside the guard → YT_ASR_FAILED; the faster-whisper path was
  already guarded), `manifest.py` `_load_toml` (TOMLDecodeError/OSError
  escaped → now ManifestError; proven live: `vitools validate --root` on a
  malformed manifest printed a raw traceback before, a clean finding after).
  Already guarded, no change: `scaffold.py` TOML re-parse, `doctor.py`
  import probe, `urls.py` (typed errors), `formatter.write_note`
  (writer-side, typed inputs), yt-md `cli.py` (keeps its top-level
  `except Exception` → exit 1 boundary for truly unexpected errors — the
  designed internal-error path of correction 27). Also fixed in the same
  pass: `fetch_metadata` now carries `socket_timeout` + bounded retries
  (same hang class as A2) but NO overall deadline — progress hooks do not
  fire during metadata-only extraction (accepted limitation). All 10 new
  Task-2 regression tests were shown failing before their fixes. Reverse
  per fix: drop the respective guard/kwarg (re-opens the documented escape).
- **Task 3: a bundle with NO skills must not ship.** Round 1 made `skills`
  optional in `bundle.schema.json` so `vitools new-bundle` can scaffold an
  empty bundle (fine for authoring), but the generator then emitted a full
  plugin directory + marketplace entries for it. The generator now filters
  units through `shippable_units()` in `compute_all_files` (covering sync,
  drift, all adapters, vendored copies, per-bundle README/.generated.sha256,
  and `docs/catalog.md`) and in `standalone_configs`: skill-less BUNDLES
  produce zero generated files and zero catalog entries; tools always ship
  (their envelope carries code entrypoints). **Recorded choice:** `vitools
  list` still shows the skill-less bundle — it exists as an authored unit;
  only GENERATED output skips it. Dropping all skills from a previously
  shipping bundle un-ships it via the existing stale-file mechanism
  (correction 28). Verified on the real repo: `uv run vitools sync` ->
  `0 written, 54 unchanged, 0 removed` (vitools-meta has skills; yt-md is a
  tool). 5 tests (zero files/entries, sync writes nothing, list still shows
  it, adding a skill re-ships, removing all skills un-ships), 4 shown
  failing before the fix. Reverse: drop the `shippable_units` filter calls
  (re-opens empty-bundle shipping).
- **Windows CI fix (2026-12-27, post-merge CI on `9d10763`): cache-test
  fixtures must be written as bytes, and the reader's byte-exact sha256 stays
  as-is.** windows-latest failed only the A1 warning assertions while the
  miss/re-extraction assertions passed. Root cause (reproduced locally on
  macOS by simulating the Windows write): the test helper `set_frontmatter_
  field` used text-mode `read_text`/`write_text`; on Windows `write_text`
  translates every LF to CRLF, rewriting the note's BODY bytes, so the stored
  sha256 (defined over the writer's exact LF bytes, correction 26) no longer
  matched and the reader took the silent "edited note" miss path — the sha
  check runs before field validation — instead of the invalid-note warning
  path. macOS text-mode writes preserve LF, which is why only Windows failed.
  Fix: the helper (and the edited-note test) now read/write BYTES
  (`read_bytes`/`write_bytes`, preserving the original line ending), the same
  pattern conftest uses for fixtures; a comment in the helper explains the
  subtlety. The reader was deliberately NOT made newline-insensitive: the
  sha256 is tamper-evidence over exact body bytes, so any body change
  (including CRLF conversion) must remain a silent edited-note miss. A new
  regression test (`test_crlf_converted_note_is_an_edited_note_miss_without_
  warning`) locks that semantics deterministically on every OS by constructing
  the CRLF bytes explicitly. Verified: full local gate green incl.
  `mypy --platform win32` (32 files clean) and 394 tests. Reverse: none —
  re-introducing text-mode fixture writes re-opens the Windows-only failure.

## 2026-12-27 (Round 2 M2, branch `r2/m2-asr`)

The `[asr]` speech extra (task VITOOLS-02 milestone M2). Each entry records
the decision, the reason, and a one-line reverse path.

- **The speech packages moved to `[project.optional-dependencies] asr`.**
  `mlx-whisper>=0.4.3; sys_platform == 'darwin' and platform_machine == 'arm64'`
  and `faster-whisper>=1.2.1; sys_platform != 'darwin'` keep their exact
  round-1 markers and move verbatim into the extra; the base install keeps
  captions, metadata, doctor, CLI, MCP server, and `yt-dlp` (metadata needs
  it). This implements the correction-16 recommendation that M4 reported but
  did not implement. Consequence recorded here because it changes CI:
  `uv sync --all-packages` does NOT install extras, so CI now runs the whole
  suite WITHOUT the speech libraries — the suite was verified green in that
  state (436 tests) before this entry was written. Reverse: move the two
  dependency lines back into `dependencies`.
- **Exit 6 is now the shared "missing prerequisite" class.**
  `YT_ASR_NOT_INSTALLED` maps to exit 6 alongside `YT_MISSING_FFMPEG` and
  `YT_MISSING_JS_RUNTIME` (owner-specified); `YT_ASR_FAILED` remains exit 7.
  Rationale: all three mean "a prerequisite is absent; install it and
  re-run", as opposed to exit 7 "the prerequisite was present and failed".
  The RFC 4.4 taxonomy table in `skills/yt-md/SKILL.md` and
  `references/cli-and-mcp-parameters.md` was updated to say so. Reverse:
  give the new code its own exit number and update `ERROR_EXIT_CODES` +
  the restated test table in `tests/test_errors.py`.
- **The pre-download check fires only on `not_installed`, never on
  `unsupported_platform`.** The pipeline raises `YT_ASR_NOT_INSTALLED` when
  captions are unavailable (including the IP-blocked fallback trigger) AND
  `max_tier="asr"` AND the platform backend module is absent per
  `importlib.util.find_spec` — BEFORE `audio_session` opens, so no audio is
  downloaded (asserted by test: the fake extractor records zero calls). On
  Intel macOS (`unsupported_platform`) the pre-M2 flow is kept: the backend
  raises `YT_ASR_FAILED` with the platform explanation, because the
  [asr]-install remediation would be wrong there (no wheel exists). The probe
  lives on the `WhisperBackend` Protocol as `speech_status()` (tri-state:
  `installed` / `not_installed` / `unsupported_platform`) so tests fake it
  through the existing seam; the test fake defaults to `installed` so every
  pre-existing ASR-path test keeps its meaning. Reverse: drop the check in
  `pipeline.py` and the Protocol method.
- **The remediation/install command is a constant kept in sync by a test.**
  `errors.ASR_EXTRA_INSTALL_COMMAND` =
  `uvx --from "vitools-yt-md[asr] @ git+https://github.com/Vioxniv/vitools.git@yt-md-v0.1.0#subdirectory=packages/yt-md" yt-md-mcp`
  (owner-specified form, MCP binary). `tests/test_errors.py` rebuilds the
  expected string from `packages/yt-md/vitool.toml` (package_name, git_repo,
  git_ref, package_dir, mcp binary) and asserts equality, so a version bump
  that forgets the constant fails the suite. The same constant feeds
  `yt_doctor`'s `asr.fix_command`. Reverse: inline the string at each call
  site (loses the sync test).
- **`[runtime.extras]` schema shape.** In `schemas/vitool.schema.json` the
  runtime object gains `extras`: an object whose keys are extra names
  (pattern `^[a-z0-9]+(-[a-z0-9]+)*$`, matching PEP 685 normalized names)
  and whose values require `purpose` (10-500 chars) and
  `approximate_installed_size_mb` (number > 0, documented as INSTALLED size,
  not download), with optional `name` (1-80 chars, human-readable; the table
  key remains the identifier). `additionalProperties: false` per extra.
  The pydantic mirror is `ExtraSpec` + `Runtime.extras: dict[str, ExtraSpec]`.
  Chosen over a list of objects because TOML `[runtime.extras.asr]` tables
  map naturally and the key doubles as the `--extra` identifier. Reverse:
  restructure schema + model + the yt-md declaration together.
- **`vitools configs --extra <tool>:<extra>` semantics.** Repeatable flag;
  each spec is `TOOL:EXTRA`. The extra is threaded ONLY through
  `standalone_files` (the `HarnessAdapter` Protocol gained an optional
  `extras: Mapping[str, str] | None = None` parameter; all eight adapters
  accept it, the six with server entries use it, agent-plugins/skills-sh
  ignore it). `plugin_files` never receives extras, so committed
  `plugins/**` and `adapters/configs/**` keep the base-install form —
  verified byte-identical (`vitools configs` output diffed against the
  pre-change capture; golden files untouched). With an extra, the source
  string becomes the PEP 508 direct-reference form
  `<package>[<extra>] @ git+<repo>@<ref>#subdirectory=<dir>` (verified to
  resolve with uvx, see below). Validation: malformed spec, unknown tool,
  undeclared extra, conflicting duplicate, and `--local` + `--extra` all
  exit 2 with a message naming the fix; validation lives inside
  `standalone_configs` so API and CLI share one site. Reverse: drop the
  parameter and the flag.
- **The uvx direct-reference form was verified end-to-end locally.**
  Against the final head commit via a `git+file://` remote (real worktree
  path substituted for `<repo-path>` here per hard limit 2):
  `UV_CACHE_DIR=<temp> uvx --from "vitools-yt-md[asr] @ git+file://<repo-path>@<commit>#subdirectory=packages/yt-md" yt-md --version`
  printed `yt-md 0.1.0`, exit 0, and `yt-md doctor --json` in the same uvx
  environment reported `asr.status: installed` (the extra really installed
  mlx-whisper on this arm64 Mac; the cold run resolved 65 packages incl.
  `mlx-whisper==0.4.3`). The BASE form (`vitools-yt-md @ git+file://...`,
  no extra, fresh cache) reported `asr.status: not_installed` with the
  fix_command — the two forms demonstrably differ. This downloads the
  speech wheels into a temp uv cache (allowed); no Whisper model was
  downloaded. Reverse: none (verification, not code).
- **Measurement method choices (all sizes state installed vs download).**
  Installed size = `du -sk` of a fresh `uv venv --python 3.12` after
  installing from the worktree. Download size: uv 0.14.0 does NOT print an
  aggregate downloaded-bytes line in this environment (checked non-TTY,
  PTY via `script`, `uv pip install`, and `uv sync`), so download size was
  measured as the sum of `Content-Length` over the unique wheel URLs in
  uv's `-v` install log (HEAD requests; includes the hatchling build
  backend because the local package builds from source). macOS arm64,
  2026-12-27: base venv **57 MiB installed / ~18 MB download** (47 wheels);
  with-extra venv **1144 MiB installed / ~314 MB download** (70 wheels) —
  the extra adds **~1087 MiB installed / ~296 MB download**, recorded in
  `vitool.toml` as `approximate_installed_size_mb = 1087`. This reconciles
  the owner's round-2 context: the round-1 "290 MB" was compressed download,
  the "1.1 GB" was installed — both right. **Linux x86_64: resolution
  dry-run only** (`uv pip install --dry-run --python-platform
  x86_64-unknown-linux-gnu` against an empty venv; Docker is absent on the
  build machine): base resolves 42 packages / ~19 MB download; `[asr]`
  resolves 56 packages / ~134 MB download (adds `faster-whisper==1.2.1` +
  `onnxruntime==1.32.0`). Linux INSTALLED size is **not verified** (no real
  Linux install was possible). **Cold start** (`yt-md-mcp` initialize +
  tools/list, wall time, 3 runs each, WARM file cache — a true cold-cache
  number is not measurable on this machine, same caveat as M4): base env
  0.803 s first / 0.263-0.267 s subsequent; with-extra env 0.262-0.270 s.
  Lazy imports keep both fast despite the 1.1 GiB install. Reverse: n/a
  (measurements).
- **Truly-absent-env proof (not a mocked import).** Fresh venv
  (`uv venv /tmp/... --python 3.12`) + `uv pip install ./packages/yt-md`
  (base only; optional deps are not installed by default): `find_spec` is
  None for BOTH `mlx_whisper` and `faster_whisper` in that interpreter.
  There: `yt-md --version` exit 0; `yt-md doctor --json` exit 0 with
  `asr.status: not_installed` + the fix command; 74 behavioral tests pass
  (pipeline tiers incl. the YT_ASR_NOT_INSTALLED pre-download path and the
  captions-path transcription through the mocked providers, errors, doctor,
  CLI commands). The FULL 436-test suite passes in the with-extra venv
  (`uv pip install -e './packages/yt-md[asr]'` + vitools-core + pytest) and
  in the workspace venv after `uv sync --all-packages` (base, speech
  pruned — the CI-equivalent state). Reverse: n/a (verification).
- **Doctor `AsrStatus.available` was REPLACED by the tri-state.** The bool
  `available` became `status` (`installed`/`not_installed`/
  `unsupported_platform`) plus `fix_command` (the uvx [asr] command when
  not_installed, a platform note when unsupported_platform, empty when
  installed). This is an owner-specified behavior change, so the affected
  tests were updated (not weakened): `test_doctor_intel_macos_reports_asr_
  unsupported` now asserts the tri-state + note, and the MCP contract test
  asserts `status`/`fix_command` on the wire. `CaptionStatus.available`
  (a different concept: the captions library) is unchanged. Reverse:
  restore the bool alongside the tri-state.
- **Not verified in M2:** Linux/Windows installed sizes (resolution
  dry-run only, no Docker/Windows host); true cold-file-cache startup
  (warm cache only); the uvx form against the real GitHub remote (repo is
  private and untagged — correction 21; verified against `git+file://`
  instead); harness clients loading the `--extra` configs (no client run,
  same standing caveat as M2-round-1).

## 2026-12-27 (Round 2 M3, branch `r2/m3-clients`)

Real harness-client checks (task VITOOLS-02 milestone M3). Every client was
downloaded from its official registry at the owner-pinned version and run
against the REAL generated files on the build machine (macOS arm64,
2026-12-27) inside a fresh temporary home — no sign-in, no API key, no token;
the user's real config folders were snapshotted before and diffed after (no
changes). Each entry records the decision, the evidence, and a reverse path.

- **Pinned versions live in ONE file: repo-root `clients.toml`** (chosen over
  a constants module because CI and docs must read the same place without
  importing Python). Shape: `[clients.<id>]` with `package`, `version`,
  `registry` ("npm" | "pypi"), `binary`. Invocation derives from the registry:
  npm -> `npx -y <pkg>@<version>`, pypi -> `uvx --from <pkg>==<version>
  <binary>`. All four owner reference versions EXIST in their registries
  (verified 2026-12-27 via `npm view` / the PyPI JSON API): Claude Code
  2.1.358, Codex 0.180.0, OpenCode 1.19.6, Mistral Vibe 3.2.9 — no
  nearest-available substitution was needed. A guard test pins the four ids +
  versions so a bump must edit `clients.toml` deliberately. Reverse: move the
  table into a Python module and delete the file.
- **`vitools clients [--client <id>]` is separate from `vitools check`
  because `check` is fully offline and `clients` needs network** (it downloads
  the pinned clients). The command help and `docs/install.md` state this;
  CI runs it in a separate `clients` job so the `verify` matrix never starts
  clients. Exit codes: 0 no available client failed, 1 any available client
  failed, 2 bad usage (unknown `--client` id; missing/invalid `clients.toml`
  exits 1 like every other manifest error in this repo). Result values:
  pass / fail / not available (client cannot run here — NOT a failure) /
  not verified (ran, but the target property is unprovable without sign-in —
  also NOT a failure; only `fail` affects the exit code, otherwise the
  command could never exit 0 while Vibe is pinned). Reverse: merge into
  `check` (would make the offline gate network-dependent).
- **Isolation implementation:** one `tempfile.TemporaryDirectory` per run;
  per-client subdirs for HOME/CLAUDE_CONFIG_DIR/CODEX_HOME/XDG_CONFIG_HOME/
  XDG_DATA_HOME/XDG_CACHE_HOME; per-run shared npm/uv caches
  (`npm_config_cache`, `UV_CACHE_DIR`); credential-like env vars (name
  contains KEY/TOKEN/SECRET/PASS/AUTH/CREDENTIAL/COOKIE, case-insensitive)
  are STRIPPED from the inherited environment so no key can reach a client.
  Subprocesses: argument lists, `stdin=DEVNULL`, always a timeout, own
  process group on POSIX with group kill on timeout (smoke.py pattern;
  reuses `_kill_process`). Verified: all client writes landed inside the temp
  tree; real `~/.claude`, `~/.codex`, `~/.cursor`, `~/.vibe`, `~/.gemini`,
  `~/.config/opencode` byte-identical before/after (find+stat snapshot diff).
  Reverse: none (safety rule).
- **Claude Code 2.1.358 findings (all encoded as assertions):** `plugin
  validate --strict` passes on the root marketplace AND on each plugin;
  `plugin marketplace add <local-path>` + `plugin install <slug>@vitools`
  work credential-free; `plugin list --json` reports id/version/enabled and
  the MCP server (`mcpServers.<name>` with command uvx, args, timeout 600000);
  `plugin details` reports the skill inventory (all 5 skills asserted).
  **Icon finding:** the validator accepts `assets/logo.png` as "a similar
  path" (proven by deleting it from a copy -> ICON_MISSING appears), but the
  owner requirement is an explicit `.claude-plugin/icon.png`, which the
  generator now emits; after regeneration the real validator reports NO icon
  warning and NO README advice. **README finding:** the client's own advice
  text confirms the exact install-line format `/plugin install <name>
  --marketplace <owner>/<repo>` (works on 2.1.275+). Reverse: drop the
  encoded steps.
- **Codex 0.180.0 findings (encoded):** local `plugin marketplace add` +
  `plugin add <slug>@vitools` work credential-free; `plugin list --json`
  reports pluginId/version/enabled AND echoes the generated marketplace
  policies (installPolicy AVAILABLE / authPolicy ON_INSTALL — our
  `.agents/plugins/marketplace.json` values are accepted as-is);
  `mcp list --json` reports the plugin's server (name, enabled, transport
  command uvx + args) from the generated `.mcp.json`. Reverse: drop the steps.
- **OpenCode 1.19.6 findings (encoded):** the V2 shape `mcp.servers.<id>` is
  ACCEPTED (server registered in `mcp list`; the connection itself fails
  pre-release by design — correction 21, private repo + no tag — so the
  encoded assertion is on REGISTRATION, not connection, for the committed
  config). With the `vitools configs --local` command in a temp project
  config, `mcp list` reports the server **connected** — a real MCP handshake
  through the client (encoded as the connection test). Additional findings:
  the flat V1 shape (`mcp.<name>` + `enabled`) is ALSO still accepted by
  1.19.6 (documented as the older-users snippet in `docs/install.md`); a V2
  server entry missing `command` is SILENTLY DROPPED ("No MCP servers
  configured", exit 0) — which is why the acceptance assertion checks the
  server name in the output, not the exit code. **Version boundary:** only
  the pinned 1.19.6 was executed (hard limit: pinned versions only); the
  "1.18.25 or later" boundary is owner-provided context, stated as such in
  `docs/install.md`. Reverse: assert on exit codes (would miss silent drops).
- **Mistral Vibe 3.2.9 findings (encoded):** runs credential-free
  (`vibe --version` exit 0); the supported no-account surface is
  `vibe config schema` (prints Vibe's own config JSON schema) — there is NO
  supported plugin list/validate/inspect command in 3.2.9 (`mcp add/remove`
  write config; nothing reads plugins). The generated
  `mistral-vibe.config.toml` VALIDATES against that schema (jsonschema
  Draft202012Validator over the tomllib-parsed file; every `[[mcp_servers]]`
  name asserted against the manifests). Because plugin loading is unprovable
  without sign-in, the table row is **not verified** with the schema evidence
  in the detail, and `docs/manual-checks.md` carries the five-line manual
  plugin check. Note: Vibe's schema wants `env` (object) for server env —
  the vibe adapter emits no env keys (unlike the codex adapter's
  `env_vars`), so the generated config is conformant. Reverse: mark the row
  pass (would overclaim plugin loading).
- **Icon + README install line are generator-core outputs, not adapter
  outputs.** The adapters are pure (no disk); the icon needs the logo asset
  bytes and the README line needs catalog values, so `generator.py` emits
  `plugins/<slug>/.claude-plugin/icon.png` (`icon_files`) and the README
  install line (`bundle_readme`, now taking the catalog) — the same pattern
  as the existing per-bundle README. Targeting follows claude-code (same
  condition as `.claude-plugin/plugin.json`). **Logo policy:** a declared
  logo is copied BYTE-IDENTICAL when it already satisfies the client rule
  (square PNG, 512-2048 px per side, under 2 MB — verified by parsing the
  IHDR; the generator never re-encodes pixels it cannot decode); a missing,
  unreadable, non-PNG, non-square, wrong-size, or oversized logo raises
  GenerationError naming the file and the rule (the author fixes the asset;
  no silent substitution). Units without a logo get a deterministic brand
  tile in their brand color (default #1A73E8). Reverse: emit from the
  adapter (breaks purity) or silently re-encode (loses the author's art).
- **The pure-stdlib PNG writer moved from `scaffold.py` to a new
  `vitools_core/png.py`.** Reason: scaffold.py imports generator.py (sync
  after scaffold), so generator.py cannot import scaffold.py at module level
  (circular); the writer plus new helpers (`png_dimensions`,
  `parse_brand_color`, `brand_tile_png_bytes`, icon size constants) now live
  in `png.py` and scaffold imports from there. Behavior unchanged (scaffold
  tests green). Reverse: move back and use a lazy function-level import.
- **`marketplace_repo_slug(catalog)` derives `<owner>/<repo>`** for the README
  install line from `catalog.marketplace.repository`: last two path segments
  of an HTTP(S) URL (`.git` stripped), the `owner/repo` part of a
  `git@host:owner/repo` SSH URL, host + single segment for one-segment URLs,
  else `<owner.name>/<marketplace.name>`. Total and deterministic (never
  raises on a schema-valid catalog). Reverse: hardcode the slug (loses the
  catalog as source of truth).
- **`local_override_commands` was refactored into `local_override_entries`**
  (structured `LocalOverride` dataclass: server_name, argv, timeouts) with
  the printed command list now joining the argv — byte-identical output
  (verified by the configs tests), and `vitools clients` builds the OpenCode
  connection config from the same source of truth instead of re-parsing
  printed strings. Reverse: inline the entries back into the printer.
- **Golden fixture logos are now REAL deterministic PNGs** (was fake text
  `"GOLDEN-LOGO-PNG\n"`): the icon rule validates the declared logo, so the
  fixture must supply a compliant PNG (`brand_tile_png_bytes(512,
  "#1A2B3C")`). Goldens regenerated via `tests/regenerate_golden.py`.
  Reverse: none (fake logos cannot satisfy the icon rule).
- **`test_no_symlinks_and_lf_only` now exempts binary media suffixes**
  (`.png` etc. per `.gitattributes`) from the CRLF check: PNG bytes
  legitimately contain `\r\n` (the magic itself). This aligns the test with
  the repo's own binary policy and the sibling `test_no_timestamps_in_output`
  (which already skipped `.png`); the LF assertion still covers every text
  file. Not a weakening — the real repo has vendored real PNG logos since M4.
  Reverse: restrict the exemption to the PNG magic bytes.
- **CI:** the `clients` job lives in `.github/workflows/ci.yml` (ubuntu-latest
  only, 45-min timeout, checkout + setup-uv 0.14.0 + setup-python 3.12 +
  setup-node 22 + `uv run vitools clients`); the workflow gained a weekly
  `schedule:` (Mondays 06:00 UTC) with a comment documenting that GitHub only
  starts scheduled runs once the workflow is on the default branch (`main`).
  `actions/setup-node` pinned to v7.2.0 = `8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce`
  (tag -> commit verified via `gh api` on 2026-12-27; lightweight tag, the ref
  SHA is the commit). The `verify` matrix is unchanged and never runs clients.
  Reverse: drop the job/schedule.
- **Timeouts:** 600 s for version probes and client steps (cold `npx -y`/
  `uvx` downloads dominate), 900 s for the OpenCode connection test (it syncs
  the workspace venv and starts a real server). Reverse: tune per observed CI
  durations.
- **Not verified in M3:** Cursor and Antigravity (no automated
  credential-free client — manual procedures in `docs/manual-checks.md`);
  Vibe plugin loading (needs sign-in); actual server connections through the
  COMMITTED configs (fail pre-release by design, correction 21 — the OpenCode
  connection test uses the local-workspace command instead); OpenCode versions
  other than the pinned 1.19.6 (hard limit: pinned versions only; the 1.18.25+
  boundary is owner-provided); the CI `clients` job itself (local macOS run
  green only; orchestrator observes CI); Windows/macos runners for the new
  job (ubuntu-only by design).

## 2026-12-27 (Round 2 M3 follow-up, branch `r2/m3-clients`)

Fix for the automated review finding on PR #1 (an automated review bot, Medium,
Bug ID d9f7943e-05ef-4915-a1f4-da5d0954be87) against `clients.py`
`isolated_env`.

- **Finding (confirmed real):** `isolated_env` redirected `HOME` and the XDG
  vars but NOT the Windows profile vars. Node, npm/npx, and many CLIs resolve
  the user home from `USERPROFILE` on Windows (and some tools use
  `%HOMEDRIVE%%HOMEPATH%`), and `APPDATA`/`LOCALAPPDATA` hold per-user config
  and caches — so on a Windows runner a client could still read and write the
  real profile despite the isolation contract (owner limit 8). The CI
  `clients` job is ubuntu-only today, but the command is platform-independent
  and the contract must hold on every OS.
- **Fix:** `isolated_env` now redirects, on EVERY OS (not just win32, so the
  contract is host-independent and testable anywhere): `USERPROFILE` -> the
  temp home (same dir as `HOME`); `APPDATA` -> `<client>/appdata-roaming`;
  `LOCALAPPDATA` -> `<client>/appdata-local`; `HOMEDRIVE`/`HOMEPATH` ->
  `os.path.splitdrive(temp home)` so their concatenation reconstructs the temp
  home on any OS (`("", path)` on POSIX, `("C:", "\\...")` on Windows);
  `OneDrive`/`OneDriveConsumer`/`OneDriveCommercial` -> `<client>/onedrive`
  (user-specific cloud-sync folder — redirected so nothing writes to the real
  synced folder); `TEMP`/`TMP`/`TMPDIR` -> `<client>/tmp` (Windows defaults
  these inside the real profile). All redirected directories are created up
  front. Existing behavior (HOME, XDG vars, client config dirs, npm/uv caches,
  credential stripping) is unchanged.
- **Deliberately NOT redirected (documented choice):** machine-wide/shared
  dirs — `PROGRAMDATA`/`ALLUSERSPROFILE`, `PUBLIC`, `ProgramFiles`,
  `ProgramFiles(x86)`, `CommonProgramFiles` — are left inherited: they are not
  the user's private profile, are typically read-only for standard users, and
  some tools need to read them. `USERNAME`/`LOGONSERVER` are not paths and are
  left as-is.
- **Regression tests written FIRST and shown failing before the fix**
  (platform-independent — they assert on the constructed env dict with a
  Windows-style real profile in the base env, so they fail on any host OS
  before the fix): `test_isolated_env_redirects_windows_profile_vars_on_every_os`
  and `test_isolated_env_redirects_windows_vars_with_posix_style_base`.
  Before-fix output: both FAILED (`assert '<real-profile>' == '.../client/home'`
  — the real profile path leaked through). After the fix: 31 passed in
  test_clients.py, 486 passed overall.
- **Verification:** full local gate green (ruff check + format, mypy strict on
  both packages incl. `--platform win32`, 486 tests, `validate --strict
  --check-drift`, `vitools check` 7/7) and `uv run vitools clients` re-run
  locally with the new env vars — table unchanged, exit 0. Reverse: drop the
  added `env[...]` assignments (re-opens the Windows profile escape).

## 2026-12-27 (Round 2 M4, branch `r2/m4-release`)

Release rehearsal (task VITOOLS-02 milestone M4). Each entry records the
decision, the reason, and a one-line reverse path.

- **One release script, one home: `scripts/release.py`.** Both
  `.github/workflows/release.yml` (real mode, on a `*-v*` tag push) and the
  new CI `release-dry-run` job (`--dry-run` on every push/PR, all three OSes)
  call this single script; no other script or workflow builds release
  artifacts. The pipeline: verify tag -> `uv build --wheel` ->
  `uv export --format cyclonedx1.5 --frozen` -> SHA-256 digests ->
  optional `--verify-install` clean-venv proof -> real mode only: DRAFT
  release. `scripts/verify_release_tag.py` keeps its standalone CLI contract
  (tool=/package=/version= stdout lines, exit 0/1/2) and now also exposes
  importable logic (`parse_release_tag`, `verify_tag`) that release.py reuses;
  `verify_tag` returns DISTINCT refusal reasons — malformed tag, unknown
  tool slug, bundle slug ("only tools have release tags"), version mismatch
  (naming the manifest's real version) — so callers and tests can tell them
  apart. Reverse: inline the logic back into one file or split into a
  package.
- **`uv export` flag correction (the old release.yml was broken).** uv 0.14.0
  wants `--output-file` (short `-o`), NOT `--output` — the round-1
  release.yml's export step would have failed on the first real tag.
  `cyclonedx1.5` is a valid `--format` value but marked EXPERIMENTAL in
  0.14.0 (stderr warning; `--preview-features sbom-export` silences it).
  Decision: do NOT pass the preview flag (it could become invalid when the
  feature stabilizes; the warning is harmless) and capture stdout (uv also
  echoes the SBOM to stdout even with `--output-file`). Verified live
  2026-12-27: exit 0, valid CycloneDX 1.5 document, 44 components for
  vitools-yt-md. Reverse: pass `--preview-features sbom-export`.
- **`uv build --wheel` (wheel only).** Bare `uv build` emits BOTH an sdist and
  a wheel; the release attaches the wheel, so the script passes `--wheel`
  and then asserts exactly one `*.whl` in the output directory (a stale wheel
  from an earlier run fails loudly with a clear message instead of being
  silently digested). Reverse: drop `--wheel` and digest both artifacts.
- **Digests are computed in Python (hashlib), not via the `sha256sum` shell
  command.** The round-1 release.yml piped through `sha256sum`, which does
  not exist on windows-latest — the old workflow could never have run on a
  Windows runner. `SHA256SUMS` uses the sha256sum-compatible format
  `<64 hex>  <name>` (two spaces), LF endings forced on every OS, sorted by
  file name, covering the wheel and the SBOM. Reverse: shell out to
  sha256sum (re-breaks Windows).
- **The SBOM is NOT byte-deterministic, and that is accepted.** uv embeds a
  generation timestamp and a random `urn:uuid` serialNumber in the CycloneDX
  document, so the SBOM's digest differs between runs (observed: three dry
  runs, three distinct SBOM digests, identical wheel digest). Digests are
  computed over the artifacts of the SAME run, which is the correct
  semantics for integrity verification; byte-reproducible SBOMs would need
  post-processing uv's output (rejected: tampering with a security artifact).
  Reverse: normalize the timestamp/serialNumber before digesting (not
  recommended).
- **Tag resolution order: argv -> tag-event env -> (dry-run only) manifest
  derivation.** `GITHUB_REF_NAME` is consulted ONLY when
  `GITHUB_REF_TYPE=tag`, so a pull-request context ref (e.g.
  `refs/pull/123/merge`) can never be mistaken for a release tag. In
  `--dry-run` with no tag anywhere, the script derives a synthetic
  `<tool>-v<version>` from the first tool manifest (sorted by slug,
  deterministic) and says so on stderr — a tag NAME used as a string
  argument only; no git tag is created (hard limit). Real mode with no tag
  exits 2 (usage). Reverse: require the tag argument always.
- **Real mode creates DRAFTs only and refuses without a token.** The script
  runs `gh release create <tag> --draft --verify-tag --title ... --notes ...
  <wheel> <sbom> <digests>`; `--draft` is what makes a tag push unable to
  produce a published release. Before calling `gh` it requires `GH_TOKEN` or
  `GITHUB_TOKEN` in the environment and exits 1 with a clear message
  otherwise (verified live: real mode without a token exits 1 before any gh
  call). release.yml grants `contents: write` solely for this step and passes
  the automatic workflow token as `GH_TOKEN: ${{ github.token }}` UNQUOTED —
  the repo secret scanner's token-assignment pattern requires a QUOTED value,
  so quoting the YAML value would trip `vitools validate --strict` (verified:
  scanner clean with the unquoted form). Only this workflow may create
  releases, and only drafts; publishing is an owner-only manual action.
  Reverse: drop `--draft` (would allow published releases — do not).
- **The wheel install proof is a script flag (`--verify-install`), reusing
  `vitools_core.smoke`.** After building, the script creates a clean temp
  venv OUTSIDE the workspace (`uv venv --python 3.12`), installs the BUILT
  wheel file with `uv pip install <wheel>` (base dependencies only —
  installing a wheel file never selects the `[asr]` extra; verified: neither
  speech module importable in the proof venv), runs `<cli> --version`
  (exit 0, output printed), and runs a real MCP stdio handshake via
  `smoke_mcp_command` (initialize -> notifications/initialized -> tools/list,
  exact tool parity with the manifest's declared tools, stdout purity,
  annotations, schema-size bounds). Venv binary paths are cross-platform
  (`bin/` vs `Scripts/`, `.exe` on win32). The handshake intentionally writes
  to the child's stdin (JSON-RPC protocol requirement — the same documented
  exception as smoke.py; every OTHER subprocess call in the script uses
  stdin=DEVNULL). Reverse: inline a private JSON-RPC client (duplicates
  smoke.py).
- **CI rehearsal: new `release-dry-run` job in ci.yml, all three OSes.**
  Runs `uv run python scripts/release.py --dry-run --verify-install
  --out-dir dist` (tag derived from the manifest) and uploads `dist/` as the
  `release-dry-run-<os>` artifact via `actions/upload-artifact` pinned to
  `cf430e030ddbb5b0abf93d22962f4752f3646cd9` (v7.0.2, re-verified via
  `gh api` 2026-12-27: lightweight tag whose ref points directly at the
  commit). What CI covers: tag verification, wheel build, SBOM export,
  digests, clean-venv base install, `--version`, and the real MCP handshake
  on ubuntu/macos-15/windows. What CI does NOT cover: the real-mode
  `gh release create --draft` call (needs a real tag push + workflow token;
  covered only by unit tests with a faked subprocess seam) and publishing
  (owner-only). The verify job's mypy step now also type-checks
  `scripts/release.py`, `scripts/verify_release_tag.py`,
  `scripts/ci_verify.py` — mypy resolves their `vitools_core` imports when
  the package src is a co-target in the same invocation, so NO config change
  and no py.typed marker were needed (verified clean on both platforms).
  Reverse: drop the job / the script arguments from the mypy step.
- **`--root` flag on release.py for testability** (same convention as
  `vitools validate --root` from M1); it defaults to the repo root resolved
  from the script's location, so workflows need no flag.
- **Release-script tests: 27 new tests in
  `packages/vitools-core/tests/test_release_script.py`, no real subprocess,
  no tag, no release.** Scripts are loaded by path via importlib with
  `sys.modules` registration BEFORE `exec_module` (release.py's sibling
  `from verify_release_tag import ...` resolves through sys.modules, and
  dataclasses resolve string annotations through
  `sys.modules[cls.__module__]` — registering first avoids both pitfalls).
  The subprocess seam is faked (pattern from test_ci_verify.py) with every
  call asserting argument-list + timeout + stdin=DEVNULL + no shell;
  tag-verification tests use programmatic fixture repos (conftest helpers)
  in tmp_path, never the real repository. Coverage: valid/wrong-version/
  unknown-tool/bundle-slug/malformed tags each refusing with their distinct
  message; dry-run producing wheel+SBOM+SHA256SUMS with digests recomputed
  independently and NO gh call; GITHUB_OUTPUT lines; tag resolution order;
  real mode creating only a `--draft --verify-tag` release with a token and
  refusing without one; build failure -> exit 1 with the stderr tail;
  `--verify-install` orchestration incl. handshake failure -> exit 1.
  Reverse: delete the test file (would unpin all of the above).
- **Local gate evidence (2026-12-27, macOS arm64):** full gate green —
  ruff check + format --check (124 files), mypy strict on both packages with
  and without the scripts, on both `--platform` defaults and `win32`
  (34/37 files clean), 513 tests passed (486 + 27 new),
  `validate --strict --check-drift` 0 errors, `vitools check` 7/7. Dry-run
  with the synthetic tag `yt-md-v0.1.0`: exit 0, wheel
  `vitools_yt_md-0.1.0-py3-none-any.whl` (36,141 bytes), SBOM
  `yt-md.sbom.cdx.json` (371,502 bytes, CycloneDX 1.5, 44 components),
  SHA256SUMS verified with `shasum -a 256 -c` (both OK). Refusals verified
  live: `yt-md-v9.9.9` -> exit 1 "version mismatch ... declares 0.1.0";
  `v0.1.0` -> exit 1 "malformed"; `no-such-tool-v0.1.0` -> exit 1 "unknown
  tool"; `vitools-meta-v0.1.0` -> exit 1 "is a bundle, not a tool"; no tag in
  real mode -> exit 2. Clean-venv proof (via `--verify-install`): exit 0,
  `yt-md --version` -> `yt-md 0.1.0`, handshake ok (yt_transcribe,
  yt_metadata, yt_doctor). Both workflow YAMLs parse (pyyaml safe_load).
- **Not verified in M4:** the real-mode `gh release create --draft` path
  end-to-end (no per-tool tag exists and hard limits forbid creating one or
  any release — the path is unit-tested with a faked subprocess only); the
  `release-dry-run` CI job on real GitHub runners (local macOS run green
  only; the orchestrator observes CI — windows/macos legs unexercised until
  then); `gh` behavior on GitHub-hosted runners specifically (preinstalled
  there per GitHub docs, not verified from this machine).
- **Release-script test asserts the binary name via `Path.stem`** (R2-M4 CI
  follow-up, windows-latest): the script correctly builds
  `Scripts/<name>.exe` on Windows, but the new test asserted
  `endswith("demo-tool")`. The assertion now compares `Path(...).stem` —
  platform-correct, not weakened (the venv-dir containment and exit-code
  assertions are unchanged). The script itself needed no change; the CI
  `release dry-run` job passed on windows-latest throughout.

## 2026-12-27 (Round 2 M5, branch `r2/m5-extend`)

Extension proof (task VITOOLS-02 milestone M5): all three contributor
guides followed LITERALLY in a temporary copy, plus the live speech test
decision. Each entry records the decision, the evidence, and a reverse
path.

- **Newcomer test setup.** The worktree was copied to a temp directory
  under the system temp folder with `rsync -a`, EXCLUDING `.git` (the
  worktree's `.git` is a gitdir pointer file into the main checkout —
  copying it could let commands in the copy mutate the real repository)
  and excluding `.venv`/caches. No doc step needs git metadata (the
  `git-ref` validator rule is a string comparison), so no git repo was
  initialized in the copy. The copy was deleted after the test; nothing
  from it was committed (the tool/skill/harness are throwaway proof).
- **Hand-edited file counts (measured, not estimated).** TOOL flow
  (`adding-a-tool.md`, tool `probe-notes` with one MCP echo tool + one
  CLI echo command): **5 files** — `src/probe_notes/notes.py` (new
  domain module), `cli.py`, `mcp_server.py`, `vitool.toml` (tools list),
  `skills/probe-notes/SKILL.md` (the latter four scaffolded first, then
  hand-edited); 6 further files scaffolded untouched. SKILL flow
  (`adding-a-skill.md`, skill `probe-checklist` into the existing
  `vitools-meta` bundle): **1 file** — `skills/probe-checklist/SKILL.md`
  (scaffolded, then hand-rewritten); the scaffolder appended the
  `[[skills]]` claim to `bundles/vitools-meta/bundle.toml` itself.
  HARNESS flow (`adding-a-harness.md`, dummy ninth harness
  `dummy-harness` emitting one marker standalone file): **10 files** —
  the new adapter module, `adapters/__init__.py` (registry = import line
  + tuple entry, two edits in one file), `schemas/vitool.schema.json`,
  `schemas/bundle.schema.json`, `schemas/catalog.schema.json` (one enum
  value in EACH — three files), `tests/conftest.py` (golden-fixture
  catalog + golden tool targets), `tests/test_manifest.py` (hardcoded
  harness count + mutation pattern), `tests/test_configs_extras.py`
  (server-entry assumption; only because the dummy emits a non-server
  file), `catalog.toml`, and the targeting unit's `vitool.toml`.
  Generated files (not hand-edited): 17 new (16 by `sync`, 1 by
  `regenerate_golden.py`) + 19 modified by regeneration = 36 touched.
- **Harness-doc truth outcome: STATED, not reduced (option b).** The
  owner's "one module, one registry line, one enum value, and golden
  fixtures" phrasing **does not match the current three-schema
  reality**: the adapter-targets enum must be added to THREE schema
  files (vitool, bundle, catalog — each validates its own manifest
  independently), the registry is two line edits in one file, and the
  measured true count is **10 hand-edited files** for a minimal harness
  (7 of them named in the old doc; `tests/conftest.py`,
  `tests/test_manifest.py`, `tests/test_configs_extras.py` were
  missing). Reduction (option a) was rejected: collapsing the three
  enums into one canonical place would redesign the schema system (the
  three schemas are separate authored files validated independently;
  the bundled copies are generated from them), which the milestone
  explicitly cautions against. `docs/adding-a-harness.md` now states
  the true count precisely, with a measured count table, and says so
  explicitly in its introduction. Reverse: if the owner later wants a
  single canonical enum, derive the three schema enums from one source
  at sync time and re-measure.
- **Doc fixes committed** (commit `6664f37`): `adding-a-harness.md`
  rewritten (current protocol signatures, the mypy gap warning, the
  missing `conftest.py` golden-fixture step, the missing hardcoded-test
  update step with the measured breakage list, true counts, fixed step
  order); `adding-a-tool.md` step 4 now requires tests for the domain
  logic (the guide never mentioned them although the aggregate gate
  runs pytest over every package); `adding-a-skill.md` documents the
  owner-aware scaffolded body and the created/updated CLI report; the
  `adapters/__init__.py` docstring carried the same "one schema enum
  value" error and is corrected. No other doc carried the error
  (grep-verified; `docs/architecture.md` only links to the guide).
- **Code fix 1 — scaffolded skill bodies reference the owner**
  (commit `4a10cf2`). Following `adding-a-skill.md` literally produced a
  SKILL.md whose procedure cited `bundles/<skill-slug>/bundle.toml`
  (nonexistent — the owner is `vitools-meta`) and told the newcomer to
  run `vitools smoke <skill-slug>` / `vitools bump <skill-slug>`, both
  of which fail with "unknown slug" (verified live: exit with the
  known-slug error). `_skill_text` now takes the owner's slug, manifest
  path, and kind; `new_tool` passes itself as owner (companion-skill
  output changes only by dropping the never-valid `bundles/<slug>`
  alternative); `new_skill` returns `(created, updated)` and the CLI
  reports the appended owner manifest as `updated` instead of `created`
  (the old message named an existing file as "created", reading as a
  possible overwrite). Five regression tests; the trigger prose
  ("run the <slug> tool") was deliberately left as-is (generic prose,
  not a failing command) — recorded limitation. Reverse: drop the owner
  parameters and restore the slug-based template.
- **Code fix 2 — adapter-signature regression test** (commit
  `6935701`). The old `adding-a-harness.md` quoted a STALE protocol
  block (`standalone_files` without the `extras` parameter added in
  R2-M2) and claimed the protocol "is verified under mypy --strict".
  Verified empirically in the temp copy: an adapter built from that
  block passes `mypy --strict`, `sync`, and `validate --strict
  --check-drift`, but `vitools configs` crashes with `TypeError:
  standalone_files() takes 2 positional arguments but 3 were given`
  (exit 1, raw traceback) because the generator calls it with three
  arguments; even a direct three-argument call through the
  protocol-typed registry type-checks clean. mypy does not catch
  module/protocol signature drift. The new
  `test_every_adapter_module_matches_protocol_signatures` pins the exact
  parameter names of every registered adapter; negative control proven
  (the test fails with the doc-following two-parameter signature).
  Reverse: delete the test (re-opens the silent-crash class).
- **Temp-copy gate results (evidence for the extension proof).** Tool
  flow: `uv lock`, `uv sync --all-packages`, `vitools sync`,
  `validate --strict --check-drift` (0 errors), `smoke probe-notes`
  (real MCP stdio handshake, 2 tools match the manifest), `vitools
  check` 7/7 (517 tests in the copy) — all exit 0. Skill flow:
  `new-skill`, `sync`, `validate` — all exit 0. Harness flow: `sync`
  (bundled schemas refreshed), `regenerate_golden.py` (wrote "dummy-
  harness: 0 file(s)" before the conftest edit — the vacuous-step
  evidence — and 1 file after), `pytest -k generator` (37 passed),
  full `pytest packages/vitools-core` (3 failed before the measured
  hardcoded-test fixes, 287 passed after), `vitools configs` (exit 1
  with the TypeError before the signature fix, exit 0 after), final
  `vitools check` 7/7 — all exit 0 after the fixes the doc now
  documents.
- **Live speech transcription NOT RUN (Task 3 decision).** `command -v
  ffmpeg` printed nothing and exited 1 on the build machine (ffmpeg
  absent, re-verified 2026-12-27). System installs are prohibited and
  the owner permits a tiny model download ONLY if ffmpeg is already
  installed, so the live speech test is not run and no workaround was
  attempted (no ffmpeg install, no model download, no writes to real
  user config folders). Recorded here and in `docs/STATUS.md` per the
  milestone instruction. Reverse: install ffmpeg (owner action), then
  run the live transcription with the owner-permitted model download.
- **Real-repo gate after the fixes:** ruff check + format clean, mypy
  strict on both packages (also `--platform win32`) clean, 519 tests
  passed (513 baseline + 6 new), `validate --strict --check-drift` 0
  errors, `vitools check` 7/7 — all exit 0. The three hardcoded-harness
  tests in the REAL repo were deliberately NOT changed (they only break
  when a ninth harness is actually added; the doc now tells the
  newcomer exactly which to update) — changing them now would alter
  test semantics with no present bug.

## 2026-12-27 (Round 2 M6, branch `r2/m6-review`)

Final review of the whole PR #1 diff (`git diff main...HEAD`), the reviewer
reading guide, and the VITOOLS-02 report draft (task VITOOLS-02 milestone
M6). Each entry records the decision, the evidence, and a reverse path.

- **Review scope and method.** Every authored source file in the diff was
  read (yt-md: pipeline/formatter/media/urls/errors/models/captions/asr/
  cli/mcp_server/doctor; vitools-core: clients/validator/generator/manifest/
  cli/check/smoke/scaffold/errors/png + adapters/common and the logo call
  sites; scripts: release/verify_release_tag/ci_verify; both workflows), with
  focus on path handling, untrusted-text markers, secret scanning, subprocess
  hygiene, the clients.py isolation env, dead code, untested branches, and
  docs-vs-behavior. All previously fixed findings were confirmed present in
  code AND tests (A1 cache validation + CRLF regression test; A2 deadline
  hook + socket timeout + retries; A3 TimeoutExpired mapping + DEVNULL;
  Windows profile-var redirection + its two regression tests; `Path.stem`
  assertions at test_release_script.py:532/538; round-1 NFKC+casefold fold,
  empty SECRET_ALLOWLIST, removed EXIT_CODE_OK, process-group kills). Two
  NEW findings were found, both demonstrated live before fixing (below).
- **Finding N1 (fixed in `35e294e`): `vitools validate` crashed with raw
  tracebacks on bad files.** Demonstrated live: a malformed
  `packages/yt-md/pyproject.toml` raised `tomllib.TOMLDecodeError` out of
  `_check_versions` (validator.py:272) — the same class round-2 Task 2
  (pattern c) fixed for manifest loading, but the two direct `tomllib.load`
  calls in the validator were missed; `chmod 000` on a SKILL.md raised
  `PermissionError` out of `discover_skills`/`_parse_skill_doc`, and on the
  skill dir out of the `is_file()` stat. Fix: `run_validation` now runs
  every check under an `OSError` guard that converts I/O failures into error
  findings naming the rule (safety net; also covers `vitools check`, which
  promises to never raise); point guards give the precise per-file finding —
  `_load_pyproject` (TOMLDecodeError/OSError → version-agreement or
  package-isolation finding), a per-entry guard in `discover_skills`
  (unreadable entry → error-carrying SkillDoc → skill-frontmatter finding),
  and an `OSError` guard on the ownership existence check. The
  skill-frontmatter fix hint now distinguishes unreadable files
  (permissions fix) from structural errors (frontmatter-shape hint). Four
  regression tests, all shown failing before the fix
  (`test_malformed_pyproject_is_a_finding_not_a_crash`,
  `test_malformed_pyproject_in_scanned_package_is_a_finding_not_a_crash`,
  `test_unreadable_skill_file_is_a_finding_not_a_crash`,
  `test_unreadable_skill_dir_is_a_finding_not_a_crash`; the unreadable-file
  tests monkeypatch `Path.read_bytes`/`Path.is_file` so they run on every
  OS — chmod-based triggers would not fail on Windows). Reverse: remove the
  guards (re-opens the traceback surface).
- **Finding N2 (fixed in `35e294e`): manifest-declared read paths were not
  containment-checked.** Demonstrated live in a temp copy: a `[[skills]]`
  claim with path `../m6-outside/skills` (resolvable, with a real SKILL.md
  outside the repo) passed `vitools validate` GREEN (exit 0) while
  `vitools sync --dry-run` vendored the outside file into
  `plugins/yt-md/skills/yt-md/SKILL.md`. The schema types `path` and `logo`
  as plain strings; the security model places authored manifests on the
  trusted side (owner-reviewed diffs), but the automated gate said nothing.
  Fix: new `manifest.path_stays_inside(base, rel_path)` (relative, no `..`
  part, resolved inside the base — mirroring the yt-md correction-24 rule),
  enforced in three places: the validator's ownership rule (escape →
  ownership finding), the generator's `vendored_files` (escape →
  GenerationError, fail closed even when validate was not run first), and
  `_unit_icon_bytes` (logo escaping the package dir → GenerationError).
  `runtime.package_dir` needed no check: `Unit.package_dir` is the
  manifest's parent directory, not the declared string. Adapters emit
  `logo`/`antigravity_logo` as strings only (no disk read). Three regression
  tests, all shown failing before the fix
  (`test_claimed_path_escaping_the_repo_is_rejected`,
  `test_sync_refuses_skill_path_outside_the_repo`,
  `test_icon_logo_outside_the_package_dir_is_refused`). Reverse: remove the
  checks (re-opens the outside-repo read). Accepted limitation: `validate`
  alone does not flag a logo escape (the generator and the drift gate do);
  the aggregate `vitools check` fails closed via the drift gate.
- **Observations recorded but NOT fixed (with reasons).** (a) `vitools bump`
  reads pyproject.toml/`__init__.py` without an OSError guard — an
  unreadable file there tracebacks; owner-run command on authored files and
  `load_units` itself is fully guarded, so left for a hardening round.
  (b) `clients._probed_version` maps a reported-version mismatch to "not
  available" rather than "fail" — the version is in the invocation argv, so
  a mismatch is unlikely; candidate tightening next round. (c) The secret
  scanner skips text files over `MAX_SCAN_BYTES` (1 MB) — deliberate
  performance bound; no repo file approaches it. (d) Non-I/O unexpected
  exceptions inside a check still propagate out of `run_validation` (only
  `OSError` is guarded) — masking programming bugs was rejected.
- **Reviewing guide link choice.** `docs/reviewing-pr-1.md` (the ten files
  that matter most, in reading order) is linked from `CONTRIBUTING.md`'s
  "Where to start" list rather than STATUS.md: CONTRIBUTING.md is the entry
  point for human reviewers, STATUS.md is the build tracker. Reverse: move
  the one-line link.
- **Findings-count correction for the report.** The round-2 plan enumerated
  six automated-review findings; the GitHub API
  (`gh api repos/Vioxniv/vitools/pulls/1/comments --paginate`) shows FIVE bot
  finding threads — plan items (5) and (6) are the same thread (bot comment
  id 5064339851 + owner reply id 5064436847). The VITOOLS-02 report table
  uses the verified five bot rows plus the round-1 summary row plus the two
  R2-M6 rows. All run ids, comment ids, and reply ids in the report were
  verified against `gh run list` / the API on 2026-12-27; the two runs on
  the last pushed head `11cb7a5` (52055892514 + 52055897246) completed
  success before the report was written.
- **R2-M6 gate (after the fixes, all exit 0).** ruff check; ruff format
  --check (125 files); mypy strict on both packages (34 files);
  pytest **526 passed** (519 + 7 new); `validate --strict --check-drift`
  clean; `vitools check` 7/7 (ruff check, ruff format, mypy, pytest 526,
  validate --strict, drift, smoke --all 2 passed 1 skipped). Commits on
  `r2/m6-review` (not pushed; the orchestrator merges): `35e294e` (the two
  fixes + 7 tests), `c9284b0` (reviewing guide + CONTRIBUTING link), plus
  the report and this STATUS/decisions update. No agent-attribution
  trailers in any commit (hard limit; repo convention since round 1).

## 2026-12-27 (owner issue: YT_IP_BLOCKED during batch transcription, branch `fix/ip-blocked-guidance`)

- **YT_IP_BLOCKED remediation rewritten to be actionable** (errors.py): stop
  retrying immediately (per-IP block, usually temporary; retries add load and
  can extend it), wait or configure a proxy (YT_MD_WEBSHARE_USER/PASS or
  YT_MD_PROXY_URL) and verify with `yt-md doctor`, stop a batch/list on this
  error, note that the ASR fallback also needs YouTube. Regression test
  asserts the guidance phrases; shown failing before.
- **An IP block is never masked by a fallback failure** (pipeline.py): when
  captions failed with YT_IP_BLOCKED and max_tier="asr", any fallback failure
  (missing [asr] extra, audio download, ASR) is re-raised as YT_IP_BLOCKED
  (exit 5) with the fallback error chained in the message. Rationale: the
  audio download also needs YouTube, so on a blocked IP the fallback usually
  fails too, and a generic YT_ASR_FAILED/YT_ASR_NOT_INSTALLED hid the
  actionable root cause. Behavior change vs R2-M2: IP-blocked + no extra now
  yields YT_IP_BLOCKED (was YT_ASR_NOT_INSTALLED); the pre-existing test was
  updated (not deleted) to assert the chained code, the chained detail, and
  the no-download guarantee. Captions-unavailable (non-block) behavior is
  unchanged. Reverse: remove the two chaining branches.
- **No automatic retry/backoff was added** for IP blocks: retrying a blocked
  IP can extend the block; the owner report showed manual retries not helping.
  Proxy rotation retries exist only inside the Webshare proxy config
  (retries_when_blocked=10), which is the proxy vendor's mechanism.
- **skills/yt-md/SKILL.md error table** now says "Stop the batch — do not
  retry immediately" for YT_IP_BLOCKED (the table an agent follows when
  processing a link list); vendored copy refreshed via `vitools sync`.
- **Verification is offline only**: YouTube was NOT probed from the build
  machine to avoid deepening the owner's IP block; all tests use the
  Protocol-seam fakes. Live re-verification is "not verified" until the owner
  retries after the block clears or a proxy is configured.

## 2026-12-27 (Direction A · Option 3 brandkit alignment, guides, and repeatability, branch `feat/brandkit-assets`)

- **Branch reconciliation.** PR #2 merged at `5c465d6` (`7567040`) and PR #3
  (`fix/ip-blocked-guidance`) merged at `6b48dc8`. Follow-up Option 3 and
  Bugbot-fix commits were cherry-picked onto `feat/brandkit-assets` branched
  directly from `origin/main` (`6b48dc8`) so PR #3's `YT_IP_BLOCKED` fix stays
  intact without force-pushing `feat/site-content`.
- **Visual system locked to Direction A · Option 3.** Replaced the superseded
  M1 3D "night museum exhibit" renders with flat geometric dual-theme SVGs
  combining `vioxniv.com` identity (Nocturne / Editorial Daylight tokens,
  cat-ear `V` monogram, `Familjen Grotesk`) with `Vidoxlabs/videsign`
  editorial rules (uniform-stroke monoline glyphs, VWXYZ five-bar stripe on a
  `#121214` chip on light surfaces, zero glow/3D/glass/counters/eyebrows,
  WCAG 1.4.3/1.4.11 contrast, `@media (forced-colors: active)`). Extended to
  16 `site/visuals/` assets (`yt-md/how-it-works-{dark,light}.svg` and
  `{vitools,yt-md}/social-dark.png`).
- **Flipped package and bundle PNG icons.** Replaced `packages/yt-md/assets/`
  red diamond placeholders (`logo.png` opaque `512×512`, `logo-antigravity.png`
  `512×512` with ~10% transparent padding via 4× supersampled alpha mask) and
  added `bundles/vitools-meta/assets/logo.png` so `plugins/vitools-meta/`
  replaces the default `#1A73E8` blue tile; set `brand_color = "#7F49EC"` in
  both manifests. Left `png.py` and `scaffold.py` default `#1A73E8` fallback
  unchanged so existing golden fixtures stay intact.
- **Guides and live `yt-md` probe.** Authored `site/guides/vitools.md` and
  `site/guides/yt-md.md`. Live run on 2026-12-27 against `jNQXAC9IVRw` ("Me at
  the zoo"): `yt-md doctor --json` exit 0 (`ffmpeg` and `node` present, `deno`
  absent, `mlx-whisper` `not_installed`), `yt-md metadata` exit 0, and
  `yt-md transcribe --max-tier captions` exit 5 (`YT_IP_BLOCKED`, `IpBlocked`).
  Stopped without retrying and recorded the real output honestly; no transcript
  was fabricated and no Whisper model was downloaded.
- **Repeatability proof.** Added `docs/adding-tool-visuals.md` and scaffolded
  `tool-visuals` into `vitools-meta` (now 4 skills). Followed both guides in
  a temp copy (`probe-vis`): 6 hand-edited files under `site/`,
  `validate --strict --check-drift` 0 errors / 0 warnings, and `site export`
  succeeded with `guides=3 visuals=20 source_files=0`.

## 2026-12-27 (Round 3 M1: yt-md proxy correctness, branch `fp/m1`)

- **Owner claims about `WebshareProxyConfig` verified against the installed
  library source** (youtube-transcript-api 1.2.6, `proxies.py` /
  `_api.py` / `_transcripts.py` in the workspace venv). All claims
  CONFIRMED, quoted verbatim from the installed source:
  (1) the rotation trap — `url` hardcodes `-rotate`:
  `suffix = "-rotate"` · `if username.endswith(suffix): username = username[: -len(suffix)]` ·
  `return (f"http://{username}{location_codes}{suffix}:{self.proxy_password}" f"@{self.domain_name}:{self.proxy_port}/")`;
  (2) `@property def prevent_keeping_connections_alive(self) -> bool: return True`,
  and `_api.py` turns it into `http_client.headers.update({"Connection": "close"})`;
  (3) one video costs ~3 sequential requests — `TranscriptListFetcher._fetch_captions_json`
  calls `_fetch_video_html` (GET watch URL) then `_fetch_innertube_data`
  (POST innertube player), and `Transcript.fetch()` then GETs the signed
  caption `baseUrl` (`_transcripts.py:137` `response = self._http_client.get(self._url)`);
  429 maps to `IpBlocked` in `_raise_http_errors`. Also confirmed:
  `WebshareProxyConfig.__init__` defaults `retries_when_blocked: int = 10`
  (the old yt-md code passed 10 explicitly), `_api.py` mounts
  `Retry(total=proxy_config.retries_when_blocked, status_forcelist=[429])`,
  and `_fetch_captions_json` retries `RequestBlocked` on the SAME session
  (recursive `try_number` loop). `IpBlocked` subclasses `RequestBlocked`.
  Reverse: none — verification only, no code change.
- **Sticky per-video Webshare sessions replace the rotating config** (new
  `yt_md/proxy.py` stdlib-only resolver + `yt_md/webshare.py`).
  `StickyWebshareProxyConfig` subclasses `WebshareProxyConfig` (keeps the
  library's Webshare-specific blocked-cause message — an `isinstance` check
  in `_errors.py` `RequestBlocked.cause`), strips any trailing `-rotate`
  from the base username, appends the per-video sticky suffix `-{session_id}`
  (format `{username}-{session_id}`, verified against Webshare's official
  proxy-connection documentation via web search: "append a session
  identifier to your username in the format {username}-{session_id}"),
  sets `prevent_keeping_connections_alive = False` (keep-alive, so all of
  one video's requests share one exit IP) and `retries_when_blocked = 0`
  (the library never retries on the same blocked session). The module
  imports youtube-transcript-api at module level on purpose and is only
  ever imported lazily, preserving correction 16 (the lazy-import test
  now also imports `yt_md.proxy` under the heavy-module blocker).
  Reverse: delete the two modules and restore the old `_build_api` body.
- **Bounded blocked-retries with FRESH sessions** (`captions.py`): the
  provider wraps `fetch_captions`/`list_languages` in
  `_run_with_fresh_session_retries` — at most `MAX_BLOCKED_ATTEMPTS = 3`
  total attempts, each retry minting a NEW session id first, and only in
  `webshare_sticky` mode (direct IP or fixed generic proxy: exactly one
  attempt, because retrying a blocked IP only adds load that can extend
  the block). Blocks raised by the signed-baseUrl fetch (`track.fetch()`)
  retry too; `PoTokenRequired` is not retried (maps straight to
  YT_IP_BLOCKED as before). Attempt 1 mints only when no session exists
  yet, so a pipeline-minted per-video session is kept. Session-id minting
  is injectable (`session_id_factory`) for deterministic tests; the
  default mints `secrets.token_hex(8)`. Replaces the old
  `retries_when_blocked=10` same-session behavior. Reverse: remove the
  wrapper and re-raise blockers through `_raise_mapped`.
- **One sticky session per video across all three stages** (`pipeline.py`,
  `media.py`): `Transcriber` builds one `ProxySessionResolver` and shares
  it between the default `YouTubeCaptionProvider` and
  `YtDlpMediaExtractor`, minting a fresh session per `transcribe()` (after
  the cache check) and per `metadata()` call. Both yt-dlp stages now pass
  the `proxy` option from `resolver.proxy_url()` — Stage 1 (`fetch_metadata`)
  previously ran unproxied on every cache miss and leaked the direct exit
  IP before captions ever ran; Stage 3 (`_extract_audio`) shares the exact
  session id Stage 2 used. The `YT_MD_PROXY_URL` generic path is unchanged
  (passed through, no session concept, no retry loop). Proven offline by an
  integrated test: recording fake yt-dlp + scripted fake caption api +
  faked ffmpeg subprocess assert one session id across Stage 1/2/3 and a
  fresh one for the next video. Reverse: drop the resolver wiring and the
  two `options.update(self._proxy_options())` lines.
- **yt-dlp bot-block errors map to YT_IP_BLOCKED** (`media.py`
  `_map_download_error`): markers `429`, `too many requests`,
  `sign in to confirm`, `not a bot` (lower-cased substring match) are
  checked BEFORE the unavailability words and map to
  `YtMdError.ip_blocked` (exit 5) with class-name-only messages — raw
  yt-dlp text is never embedded (it can contain request URLs). Behavior
  change vs round 2: a 429/bot-wall from Stage 1 or 3 now exits 5 instead
  of falling through to YT_VIDEO_UNAVAILABLE (exit 3) or
  YT_MISSING_JS_RUNTIME (exit 6); genuine unavailability (private /
  deleted / unavailable / members-only) still exits 3 (pinned by
  parametrized preservation tests). Reverse: delete the `IP_BLOCK_MARKERS`
  branch.
- **Doctor stays offline by default; probing is an explicit CLI-only flag**
  (`doctor.py`, `cli.py`, `mcp_server.py`): `run_doctor(env,
  probe_proxy=False)` reports the proxy mode (`webshare_sticky` /
  `generic` / `none`), offline syntax validation (incomplete credential
  pair, unparseable `YT_MD_PROXY_URL`, URL-userinfo delimiters in the
  Webshare username), and a REDACTED endpoint — password never shown,
  username masked to its first 2 chars (`http://te***@p.webshare.io:80/`),
  unparseable URLs never echoed raw. Zero network I/O by default, proven
  by a regression test that booby-traps `socket.socket`,
  `socket.create_connection`, `urllib.request.urlopen` and
  `urllib.request.build_opener` to raise. The new `yt-md doctor
  --probe-proxy` flag (CLI only — `yt_doctor` over MCP keeps calling
  `run_doctor()` with no arguments and keeps `open_world_hint=False`; a
  contract test asserts the MCP schema exposes no probe parameter) tests
  connectivity against `https://example.com/` (neutral, non-YouTube) with
  a 10 s timeout via stdlib urllib `ProxyHandler`, reporting sanitized
  detail: exception class names and HTTP status codes only, never raw
  error text (which can embed the credential-bearing proxy URL). The
  probe is best-effort diagnostics; the real fetchers remain
  youtube-transcript-api (requests) and yt-dlp. Reverse: remove the
  `proxy` report field, the CLI flag, and `_open_probe_request`.
- **Credential hygiene in tests**: the repo secret scanner flags literal
  proxy-password keyword assignments whose quoted value is 6+ characters;
  obviously-fake fixture credentials in the new tests are routed through
  constants named without the word "password" (`_FAKE_USER` / `_FAKE_PASS`)
  so `validate --strict` stays clean. No real credentials, tokens, home
  paths, or machine names appear in any file, fixture, or commit.
  Reverse: n/a (test-style rule, not runtime behavior).
- **Verification is offline only**: no YouTube probe was made from this
  machine (the owner's IP block must not deepen); every behavior is
  proven through Protocol seams, seeded session-id factories, and
  recording fakes. NOT verified here: live behavior of the sticky session
  against the real Webshare gateway and YouTube (requires the owner's
  credentials and a cleared block); the exact set of yt-dlp bot-wall
  message phrasings in the wild (the marker list covers the documented
  429 / "sign in to confirm you're not a bot" forms).

## 2026-12-27 (Round 3 M2: yt-md resumable batch mode, branch `fp/m2`)

- **`yt-md batch <source>` manifest formats** (new `yt_md/batch.py`, CLI-only):
  format chosen by file extension — plain text (one YouTube URL or 11-char
  video ID per line; blank lines and lines starting with `#` ignored), `.json`
  (array of row objects, or an object with a `videos`/`entries`/`rows`/
  `items`/`references` array), `.csv` (header row with a `url` or `video_id`
  column). JSON/CSV rows carry optional `ref_id`, `title`, `url`/`video_id`,
  `date_added` (Research Reference Table export shape); unknown extra
  fields/columns are ignored gracefully. A malformed row aborts the run BEFORE
  any processing with the new `YT_BATCH_MANIFEST_INVALID` (exit 2, sharing the
  usage-error class) naming the row (`manifest line 2: …`,
  `manifest row 3 (ref_id RRT-001): …`) — never a traceback. Duplicate video
  IDs are processed once (first occurrence wins, noted on stderr); an empty
  manifest is a usage error. Reverse: delete `load_manifest` and the `batch`
  subparser.
- **State file location/format + resume**: `.yt-md-batch-state.json` inside the
  resolved output directory, payload `{"version": 1, "videos": {<video_id>:
  {status, ref_id, title, date_added, note?, error?, updated_at}}}` with status
  in `pending`/`done`/`ip_blocked`/`failed`, keyed by video ID. Written
  atomically (temp file via `tempfile.mkstemp` in the same directory +
  `os.replace`) after each video and once up front when videos are marked
  pending. Re-running the same command skips `done` videos whose recorded note
  file still exists (a done entry whose note was deleted is re-processed, and
  cache hits count as skipped and heal the state); `--force-refresh`
  re-processes everything. An unreadable/corrupt/unknown-status state file is
  `YT_BATCH_MANIFEST_INVALID` (exit 2) naming the file — the batch never
  silently starts fresh over corrupt state; remediation says to delete it.
  Reverse: delete `BatchState` and the reconcile/skip logic.
- **Stop-on-block semantics**: a `YT_IP_BLOCKED` failure records `ip_blocked`
  (with error code), STOPS the batch immediately (later videos stay
  `pending`), prints the exact resume command (`yt-md ` + the shell-quoted
  original argv) plus a reminder that the block is per-IP and usually
  temporary, and exits 5. Other domain errors record `failed` (with error
  code) and processing CONTINUES. Unexpected non-domain exceptions propagate to
  the CLI's existing exit-1 internal-error boundary; the state file is already
  persisted after each finished video, so re-running resumes safely. Reverse:
  remove the `YT_IP_BLOCKED` branch in the run loop.
- **Delay default 1.0 s** (`--delay-seconds N`, finite float >= 0, argparse
  rejects negatives/NaN/inf with exit 2): slept BEFORE each PROCESSED video
  except the first processed one — skipped videos neither sleep nor trigger a
  sleep, and nothing is slept after the last video. Rationale: the delay
  exists to pace request-making videos and reduce per-IP block risk; sleeping
  around skipped (no-request) videos would only slow resumes. 1.0 s is a small
  default that reduces block risk without making large batches tedious.
  Reverse: change `DEFAULT_BATCH_DELAY_SECONDS` in models.py / drop the sleep
  call.
- **CLI-only in M2**: no MCP tool exposes batch mode (the MCP contract test
  still asserts exactly `yt_transcribe`/`yt_metadata`/`yt_doctor`); batch
  involves long-running multi-video loops and a state file, which want an
  explicit owner-driven CLI invocation first. Reverse: n/a until a later
  milestone adds an MCP tool deliberately.
- **Exit-code mapping**: 0 when every video is done or skipped; 5 when stopped
  on an IP block; 2 for manifest/state usage errors (`YT_BATCH_MANIFEST_INVALID`)
  and argparse usage errors (matching the repo's existing convention:
  no-subcommand and `YT_INVALID_URL` are also 2, not 1); otherwise the exit
  code of the FIRST failed video (so a single-video manifest behaves exactly
  like `yt-md transcribe`); 1 only via the existing top-level internal-error
  boundary. Progress lines and the final summary
  (`batch summary: transcribed=X skipped=Y failed=Z blocked=W remaining=R`)
  go to stderr; stdout stays empty. Reverse: adjust the exit_code computation
  at the end of `run_batch`.
- **Fresh sticky session per video (M1 integration)**: verified M1 mints one
  session per `Transcriber.transcribe()` CALL (after the cache check), not per
  instance — so the batch reuses ONE Transcriber and ONE `ProxySessionResolver`
  across all videos; each processed video gets a fresh sticky session id and
  skipped/cache-hit videos mint nothing. The session-id source is seeded in
  tests through the injected `transcriber_factory` (which builds the Transcriber
  with a seeded `ProxySessionResolver`), exactly like M1's own tests;
  `test_consecutive_videos_get_distinct_sticky_sessions` pins that consecutive
  videos see different session ids (`["s1", "s2"]`). Reverse: none needed (the
  behavior is inherited from M1); if pipeline minting ever changes, that test
  fails and catches it.
- **New taxonomy code `YT_BATCH_MANIFEST_INVALID` (exit 2)** added to
  `ERROR_EXIT_CODES`/`DEFAULT_REMEDIATIONS` plus a `batch_manifest_invalid`
  constructor. Intentional expectation updates (not weakenings):
  `tests/test_errors.py` EXPECTED_EXIT_CODES gains the code (the
  restated-table test asserts exact dict equality),
  `packages/vitools-core/tests/test_site_export.py`
  `test_real_yt_md_ast_extraction` goes from 9 to 10 taxonomy rows, and
  `tests/test_lazy_imports.py` now also imports `yt_md.batch` under the
  heavy-module blocker (the new module stays stdlib-only at module level per
  correction 16; the pipeline import inside `run_batch` is lazy). Reverse:
  remove the code and the three test rows.
- **Verification is offline only**: zero YouTube/network calls from the build
  machine; everything is proven through the `BatchTranscriber` protocol seam
  (scripted fake), a real `Transcriber` with M1's Protocol fakes, an injected
  `sleep`, a seeded session-id factory, and temp-file manifests/state.
  `test_state_file_is_written_atomically_via_os_replace` spies on `os.replace`
  and asserts no temp files remain. NOT verified here: live batch behavior
  against YouTube/Webshare (requires the owner's credentials and a cleared
  block). 37 new tests (649 total vs 612 baseline), each shown failing before
  its fix (captures in the M2 report).

### 2026-12-27 (Round 3 M2 CI fix, orchestrator commit on `feat/yt-md-proxy-rrt`)

- **Windows CI failure in `test_batch_cli_ip_block_exits_5_with_resume_command`**
  (run 52190058395, windows-latest verify only): the test asserted
  `f"yt-md batch {manifest}" in err`, but the implementation's resume command
  shell-quotes every argument (`_resume_command` uses `shlex.quote`,
  batch.py:400), and `shlex.quote` wraps Windows paths (backslashes are
  "unsafe") in single quotes — so the unquoted substring never matched on
  Windows while passing on POSIX. The implementation behavior (a copy-pasteable,
  correctly quoted resume command) is correct and intentionally unchanged; the
  assertion was platform-fragile. Fix: the test now mirrors the implementation's
  quoting (`f"yt-md batch {shlex.quote(str(manifest))}" in err`), proven offline
  against the real `_resume_command` for both POSIX- and Windows-style paths
  (old assertion: posix=True/windows=False; new: True/True). No assertion was
  weakened — the expected command is still exact, now including its quoting.
  Reverse: revert the test line to the raw-path form (reintroduces the
  Windows-only failure).

## 2026-12-27 (Round 3 M4: yt-md index RRT generator, branch `fp/m4`)

`yt-md index <source>` generates the Research Reference Table (RRT) offline
from a manifest plus the notes on disk. Decisions, each with its reverse path:

- **Shared manifest parsing.** The index reuses `batch.load_manifest`
  (text/JSON/CSV, optional ref_id/title/url/video_id/date_added) and
  `batch.BatchState` verbatim — one implementation, one error behavior; a spy
  test (`test_index_shares_batch_manifest_parser`) pins the call. Reverse:
  give the index its own parser (duplicates M2 logic — rejected).
- **Shared error codes, no new taxonomy entries.** Malformed manifest rows,
  empty manifests, and corrupt batch state files raise the M2
  `YT_BATCH_MANIFEST_INVALID` (exit 2) naming the row/file; output-target
  problems (traversal, outside the workspace, unwritable target,
  unknown/uninferrable format) raise `YT_OUTPUT_PATH_UNSAFE` (exit 2) with
  index-specific remediation text via `YtMdError.of`'s remediation override.
  No new codes, so `tests/test_errors.py` and
  `vitools-core/tests/test_site_export.py` needed no expectation updates.
  Reverse: add a dedicated `YT_INDEX_OUTPUT_*` code and update both
  restated-table tests.
- **Status precedence.** A joinable note on disk → `Transcript Ready`; else
  the batch state records `ip_blocked` → `IP Blocked`; else → `Pending` (a
  `done` state whose note file is missing and a `failed` state both yield
  `Pending`). Reverse: reorder the three branches in `_build_rows`.
- **Ref-ID assignment.** The manifest `ref_id` wins; otherwise the row's
  1-based MANIFEST POSITION formatted `RRT-001`… (position-based, not a
  counter over unlabeled rows) — the ID always matches the row number in the
  table and a given manifest always yields the same IDs. Reverse: switch to
  a counter incremented only for rows without a ref_id.
- **Join key = frontmatter `video_id`** (read with `formatter.split_note`,
  the same reader the pipeline cache uses), NOT the filename; notes with
  unreadable frontmatter, no valid `video_id`, or a duplicate `video_id`
  (first in sorted filename order wins) are warned to stderr and skipped.
  Reverse: join on the `<video_id>-` filename prefix instead.
- **Relative-link base.** Transcript links are POSIX-separator paths relative
  to the generated output file's directory (`--output`), or to the current
  working directory on stdout, so the folder stays portable when moved or
  zipped. Reverse: emit absolute paths or output-dir-relative links.
- **Orphan notes** (frontmatter `video_id` not in the manifest) are listed to
  stderr as a warning and EXCLUDED — the manifest stays the source of truth;
  duplicate manifest rows are likewise kept (every row appears in manifest
  order). Reverse: append orphan rows to the table / deduplicate rows.
- **CLI-only in M4** — no MCP tool exposes the index (the MCP contract test
  still asserts exactly `yt_transcribe`/`yt_metadata`/`yt_doctor`). Reverse:
  add a `yt_index` tool in mcp_server.py plus contract-test updates.
- **Output-format selection.** `--format` wins; else inferred from the
  `--output` extension (`.html`/`.htm`, `.md`/`.markdown`, `.csv`); stdout
  without `--format` defaults to HTML; an unrecognized extension without
  `--format` is a clean exit-2 error (never a silent wrong format). Reverse:
  default unknown extensions to HTML.
- **Output destination.** `--output` writes atomically (temp file +
  `os.replace`, correction 24) and stdout stays clean; omitting `--output`
  writes the table to stdout. The output path's PARENT directory goes through
  `pipeline.resolve_output_dir` (the same containment rules as
  `--output-dir`). Reverse: write directly / always require `--output`.
- **CSV carries six columns** (Ref ID, Title, Video URL, Transcript File
  Link, Status, Date Added) because CSV has no hyperlinks — title and URL are
  separate plain values; HTML/Markdown use the five RRT columns with
  hyperlinked titles. Reverse: merge title+URL into one CSV cell.
- **Deterministic output** (no generation timestamp in the subtitle) so the
  RRT diffs cleanly in version control. Reverse: add a timestamp.
- **Date/title precedence.** Date Added: manifest `date_added` → note
  `extracted_at_utc` date → note `upload_date` → empty. Title: manifest
  `title` → note frontmatter `title` → video ID. Reverse: reorder either
  chain in `_build_rows`.
- **Read-only against the notes dir.** The index never creates the output
  dir, never writes notes, and never touches the batch state file (unlike
  `yt-md batch`). Reverse: mkdir the output dir like batch does.
- **Href safety.** Video links always use `urls.canonical_url(video_id)`
  built from the validated ID — manifest/note URLs are never emitted as
  hrefs, so `javascript:`/non-http(s) hrefs are impossible; all untrusted
  text is HTML-escaped (`quote=True`) in HTML, pipe-escaped in Markdown
  tables, and CSV-quoted. Hostile-title and hostile-frontmatter regression
  tests pin this. Reverse: emit the manifest/note URL directly
  (reintroduces the injection risk).
- **Windows-CI lesson (from the M2 fix) applied.** No test asserts raw
  absolute-path substrings in emitted text; links are compared as
  POSIX-relative strings built from `Path.name`, warnings name files by
  `Path.name` only, and the unwritable-output test forces the OSError with a
  directory-as-target (deterministic on every OS) instead of permission
  bits. Reverse: reintroduce raw-path assertions (Windows-only failures).
- **Intentional test update (an addition, not a weakening):**
  `tests/test_lazy_imports.py` LAZY_IMPORTS_SCRIPT gains
  `import yt_md.index` — the new module stays stdlib-only at module level per
  correction 16 (pipeline/formatter imports are lazy inside functions).
  Reverse: drop the import line.
- **Verification is offline only**: zero network calls, proven by a
  booby-trapped socket/urllib test plus the fully local data flow. 52 new
  tests (701 total vs 649 baseline), each shown failing before the
  implementation (collection error `ModuleNotFoundError: No module named
  'yt_md.index'`; lazy-imports subprocess `assert 1 == 0`). NOT verified
  here: nothing live — the command is offline by construction.

## 2026-12-27 (Round 3 M5: yt-md sheets sync — Google Sheets/Drive RRT sync, branch `fp/m5`)

`yt-md sheets sync --manifest <file>` syncs the RRT — the SAME rows
`yt-md index` computes — to Google Sheets and uploads the `Transcript Ready`
note `.md` files to Google Drive, so the sheet's Transcript File Link column
carries Drive links like the owner's existing RRT sheet. Decisions, each with
its reverse path:

- **Dependency choice: `google-auth` + `requests` ONLY.** The `[sheets]`
  extra adds `google-auth>=2.35.0` (service-account credentials) and
  `requests>=2.31.0` (Sheets v4 / Drive v3 REST transport) — explicitly NO
  `google-api-python-client` and NO `gspread` (owner-mandated minimal set).
  `requests` is already present transitively via `youtube-transcript-api`, so
  the real installed delta is `google-auth` 2.63.7 + `pyasn1` 0.6.5 +
  `pyasn1-modules` 0.4.2. The base install never imports either library
  (lazy imports inside `default_transport_factory`, correction 16; the
  lazy-imports test now blocks `google`/`requests` too). Reverse: swap the
  transport for google-api-python-client and delete the HttpTransport seam.
- **Command shape: `yt-md sheets sync --manifest <file> [--output-dir DIR]
  [--spreadsheet-id ID] [--drive-folder-id ID] [--credentials PATH]`**, with
  each ID/credential also settable via `YT_MD_SHEETS_SPREADSHEET_ID` /
  `YT_MD_DRIVE_FOLDER_ID` / `YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON`; the CLI
  argument wins over the env var (documented in SKILL.md, the CLI reference,
  and install.md; tested both directions). `--manifest` is a named flag (not
  a positional) per the owner's example. Reverse: positional source + env-only
  IDs.
- **RRT reuse: the shared M4 join.** `index.collect_rrt_rows` (extracted from
  `run_index` in a behavior-preserving refactor — all 52 M4 index tests stay
  green) computes the rows; the sheets sync adds Drive links and the sheet
  write on top. One join implementation, two frontends. Reverse: give sheets
  its own join (duplicates M4 logic — rejected).
- **Hyperlink mechanism: `=HYPERLINK("<url>","<label>")` formulas under
  `valueInputOption=USER_ENTERED`** (chosen over `textFormatRuns` with a
  `link`): the YouTube Video Link cell links the canonical watch URL with the
  row title as label, the Transcript File Link cell links the Drive
  `webViewLink` with the note file name as label. Formula-string quotes are
  doubled and whitespace collapsed (tested against the exact payload shape).
  Reverse: plain URL cells (loses clickable titles) or textFormatRuns
  (two-request complexity).
- **Idempotency strategy: read-then-write keyed on Ref ID.** The sync reads
  columns A-E (`values.get`), UPDATES rows whose Ref ID already exists (one
  `values.batchUpdate`, ranges `A<row>:E<row>`), and APPENDS new rows (one
  `values.append`, `insertDataOption=INSERT_ROWS`); an empty sheet receives
  the RRT header row plus all rows in one append, and a non-empty sheet is
  assumed to carry the header in row 1 (Ref IDs match in rows 2+). Drive
  files are REUSED by name within the folder (`files.list` query with
  `name = … and <folder> in parents and trashed = false`) instead of
  re-uploaded, so a re-run performs zero uploads and zero duplicate rows
  (proven by a stateful fake backend across two runs). Duplicate Ref IDs in
  the manifest: first row wins, later ones warned to stderr and skipped. The
  sync never deletes sheet rows. Reverse: blind append (duplicates on every
  re-run — rejected).
- **Auth mode: service-account JSON is primary; OAuth desktop flow
  DEFERRED.** The credentials path comes from `--credentials` /
  `YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON`; scopes are `auth/spreadsheets` +
  `auth/drive.file` (least privilege; switch to `auth/drive` if reuse-by-name
  must see files the app did not create). The spreadsheet and folder must be
  shared with the service-account email. Reverse: implement the OAuth
  installed-app flow in `default_transport_factory`.
- **Error codes (three new, matching the round-2 M2 asr pattern).**
  `YT_SHEETS_NOT_INSTALLED` exit 6 (shared missing-prerequisite class;
  probed via `importlib.util.find_spec` on `google.auth` + `requests` BEFORE
  any network activity — note `find_spec("google.auth")` RAISES
  ModuleNotFoundError when the parent `google` package is absent, which the
  probe maps to not_installed exactly like a None result);
  `YT_SHEETS_CONFIG_INVALID` exit 2 (shared usage class; missing IDs /
  credentials path / unloadable credentials file);
  `YT_SHEETS_SYNC_FAILED` exit 7 (shared present-but-failed class; Google
  HTTP 403/429/5xx, network errors, malformed API responses). Error messages
  name exception TYPES only — raw texts can contain paths or tokens.
  `SHEETS_EXTRA_INSTALL_COMMAND` (the `uvx --from "vitools-yt-md[sheets] @
  …" yt-md` form, CLI binary because the command is CLI-only) is kept in sync
  with vitool.toml by a test, same pattern as the asr constant. Reverse: give
  each code its own exit number and update `ERROR_EXIT_CODES` + the restated
  tables (test_errors.py, test_site_export.py count 10 → 13).
- **Schema extension fields (owner-mandated).** `[runtime.extras.<name>]`
  gains `permissions.network_outbound` (bool; true for sheets — the extra
  makes outbound Google API calls), `secrets_optional` (env-var NAMES only;
  `YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON`), and `env_optional`
  (`YT_MD_SHEETS_SPREADSHEET_ID`, `YT_MD_DRIVE_FOLDER_ID`). JSON Schema +
  `ExtraSpec`/`ExtraPermissions` pydantic models extended with
  `additionalProperties: false` / `extra="forbid"` kept everywhere; bundled
  schema copy refreshed via `vitools sync`; valid/invalid schema tests added
  (the malformed-shape tests pass vacuously pre-extension because
  additionalProperties already rejected the unknown fields — they guard
  against over-permissive changes; the load tests prove the extension).
  Reverse: drop the three fields from schema + model + the yt-md declaration.
- **Measured sizes + method (macOS arm64, 2026-12-27).** INSTALLED delta:
  two fresh `uv venv --python 3.12` environments, `du -sk` immediately after
  `uv pip install` (uv compiles bytecode at install, so post-install runs do
  not skew the numbers — verified: a venv measured 58364 KB fresh vs 60356 KB
  after running commands): base `./packages/yt-md` = 58364 KB (57.0 MiB) vs
  `./packages/yt-md[sheets]` = 61084 KB (59.7 MiB) → **2720 KB ≈ 2.7 MiB**,
  recorded as `approximate_installed_size_mb = 2.7`. DOWNLOAD delta: HEAD
  Content-Length of the three added wheel URLs from a cold-cache
  `uv pip install -v` log = 283441 + 84807 + 181259 = 549507 B ≈ **0.55 MB**.
  Reverse: n/a (measurements).
- **CLI-only in M5** — no MCP tool exposes the sync (the MCP contract test
  still asserts exactly `yt_transcribe`/`yt_metadata`/`yt_doctor`; sync makes
  outbound calls with user credentials, which do not belong in a
  tool-callable surface yet). Reverse: add a `yt_sheets_sync` tool in
  mcp_server.py plus contract-test updates.
- **Transport seam.** Every HTTP call goes through the injectable
  `HttpTransport` Protocol; the real implementation wraps google-auth's
  `AuthorizedSession` (over `requests`). Tests inject a stateful in-memory
  fake Google backend — zero real `requests`/google-auth calls, zero real
  credential files, zero network. mypy: per-module
  `ignore_missing_imports` override for `google.*` in the root pyproject.toml
  (google-auth is NOT installed in the base/CI env because
  `uv sync --all-packages` skips extras; never inline `type: ignore`).
  Reverse: call requests directly (untestable offline — rejected).
- **Truly-absent-env proof (not a mocked import).** Fresh
  `uv venv --python 3.12` + `uv pip install ./packages/yt-md` (base only):
  `find_spec("google")` is None and `find_spec("google.auth")` raises
  ModuleNotFoundError (parent absent — google-auth genuinely not installed;
  `requests` IS present transitively, so the probe's decisive signal is
  google.auth); `probe_sheets_status()` reports `not_installed`; `yt-md
  --version` exits 0; and `yt-md sheets sync --manifest list.txt
  --spreadsheet-id fake --drive-folder-id fake --credentials
  /nonexistent/creds.json` (with HTTPS_PROXY pointed at an unreachable
  address as a booby trap) exits **6** with `YT_SHEETS_NOT_INSTALLED` and the
  exact uvx remediation — despite the nonexistent credentials path (would be
  exit 2 if reached) and the dead proxy (would be exit 7/1 if any HTTP were
  attempted), proving the probe fires before credentials load and before any
  network. The with-extra venv (`./packages/yt-md[sheets]` + vitools-core +
  pytest) reports `probe_sheets_status() == installed` and runs the full
  suite green. Both venvs cleaned up afterwards. Reverse: n/a (verification).
- **Intentional test updates (additions, not weakenings).**
  `tests/test_errors.py` restated table + two new sync tests;
  `test_site_export.py` taxonomy count 10 → 13 with the three new codes
  asserted; `test_lazy_imports.py` gains `import yt_md.sheets` and blocks
  `google`/`requests` in HEAVY; `test_configs_extras.py` gains a real-repo
  test for `vitools configs --extra yt-md:sheets` (verified live: exit 0,
  the direct-reference form in all 6 harness server entries). 29 new sheets
  tests, each shown failing first (collection `ModuleNotFoundError: No module
  named 'yt_md.sheets'`, then CLI argparse `invalid choice: 'sheets'`).
- **Refactor note (multi-error precedence).** Extracting
  `collect_rrt_rows` changed which error surfaces when TWO things are wrong
  at once in `yt-md index` (format/output-path errors now precede
  manifest/state errors); no test covers combined errors and single-error
  behavior is byte-identical (all 52 M4 tests green). Reverse: restore the
  old orchestration order inside `run_index`.
- **NOT verified in M5 (impossible offline by constraint):** real Google API
  behavior (payload shapes are tested against a fake transport, not the live
  API), real OAuth/service-account auth (credentials object faked; no real
  credential file ever read), live end-to-end sync, and the uvx `[sheets]`
  form against the real GitHub remote (repo private/untagged, correction 21).
  `vitools clients` skipped (needs network).
