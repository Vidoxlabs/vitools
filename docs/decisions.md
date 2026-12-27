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
- **Secret scanner self-exemption.** Patterns require substantial token
  bodies (e.g. 20+ chars after a prefix) so prose mentions do not match; a
  narrow, commented allow-list entry exempts exactly
  `packages/vitools-core/src/vitools_core/validator.py` (the file that defines
  the patterns) via `SECRET_ALLOWLIST`. Test fixtures build fake tokens by
  concatenation so no test source contains a contiguous match. Reverse: remove
  the allow-list entry and rely on pattern shape alone.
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
