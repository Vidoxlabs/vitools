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
