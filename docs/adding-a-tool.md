# Adding a tool

This guide is followed verbatim in a temp copy during review, so every command
below was verified against the real CLI (`uv run vitools <cmd> --help`). Run
every command from the repository root.

## Steps

1. **Check for slug collisions.** Slugs are unique across tools and bundles.

   ```sh
   uv run vitools list
   ```

2. **Scaffold the tool package and its companion skill.**

   ```sh
   uv run vitools new <slug> --display-name "..." --description "..." --with-mcp --with-cli
   ```

   - `<slug>`: kebab-case, matches `^[a-z0-9]+(-[a-z0-9]+)*$`, max 64 chars.
   - `--display-name`: 2–80 chars. Must **not** start with `Antigravity`,
     `Gemini`, `Claude`, or `Cursor`, and must **not** end with `Plugin` or
     `MCP` (Antigravity displayName rule, enforced by the schema and the
     scaffolder).
   - `--description`: 10–1024 chars, single line, third person (no
     "you"/"your").
   - `--with-mcp` scaffolds the MCP server entrypoint (`mcp>=2.2.0,<3.0.0`);
     `--with-cli` scaffolds the CLI entrypoint. Omit both to scaffold no
     entrypoint (add them later by editing the manifest and creating the
     module).
   - The scaffolder validates everything in memory before writing, never
     overwrites an existing path, and re-runs `vitools sync` automatically.

3. **Refresh the workspace lockfile and environment.**

   ```sh
   uv lock && uv sync --all-packages
   ```

4. **Implement the domain logic** in `packages/<slug>/src/<pkg>/`. The
   scaffolded package is standalone-installable: it declares **zero workspace
   dependencies** (only PyPI-resolvable dependencies; no `[tool.uv.sources]`
   workspace entries — the `package-isolation` validator rule fails otherwise).
   **Add tests for your logic** in `packages/<slug>/tests/` (the scaffolded
   test file covers only the scaffold defaults): the aggregate gate
   (`vitools check`) runs pytest over every package, and the repo's definition
   of done requires the suite green — a tool whose logic has no tests still
   passes the gates but ships unverified behavior. (Step added after the
   round-2 M5 newcomer test found the guide never mentioned tests.)

5. **Edit `packages/<slug>/vitool.toml`** fields that need real values:
   `short_description`, `keywords`, `homepage`, `logo`/`antigravity_logo`
   paths, `brand_color`, `suggested_prompts`, `[runtime]` platform markers,
   `[entrypoints]` tools list, `[permissions]`, and `[[skills]]` entries.
   Keep these invariants (the validator enforces them):

   - `tool.version` in `vitool.toml` **must equal** `project.version` in the
     same package's `pyproject.toml` (`version-agreement` rule).
   - `runtime.git_ref` **must be** `<slug>-v<version>` (e.g. `my-tool-v0.1.0`)
     for `launch_strategy = "uvx-git"` (the `git-ref` rule; other launch
     strategies do not fetch from git, so the rule does not apply to them).
   - Reserved values (`node`, `rust`, `uvx-pypi`, `npx`, `streamable-http`)
     are schema-valid but **not implemented** — do not use them.

6. **Author or extend the companion skill** at `skills/<slug>/SKILL.md`
   (scaffolded by `vitools new`). Follow the SKILL.md contract in
   [docs/adding-a-skill.md](adding-a-skill.md).

7. **Regenerate all generated files.**

   ```sh
   uv run vitools sync
   ```

   Never hand-edit anything under `plugins/**`, the marketplace catalogs
   (`.claude-plugin/marketplace.json`, `.cursor-plugin/marketplace.json`,
   `.agents/plugins/marketplace.json`), `adapters/configs/**`,
   `skills.sh.json`, `docs/catalog.md`, or the bundled schema copies in
   `packages/vitools-core/src/vitools_core/schemas/` — `sync` owns all of
   them.

8. **Validate, including the generated-file drift gate.**

   ```sh
   uv run vitools validate --strict --check-drift
   ```

9. **Smoke-test the tool** (CLI `--help`/`--version` probes plus a real MCP
   stdio JSON-RPC handshake for tools with an MCP entrypoint).

   ```sh
   uv run vitools smoke <slug>
   ```

10. **Run the aggregate gate** (ruff, format, mypy, pytest, validate --strict,
    drift, smoke --all in one pass/fail table).

    ```sh
    uv run vitools check
    ```

11. **Add visuals and a site guide.** Follow
    [docs/adding-tool-visuals.md](adding-tool-visuals.md) to add Option 3
    dual-theme SVGs, plugin PNG icons, `site/guides/<slug>.md`, and verify
    `uv run vitools site export` (or opt out with `site = false` and a reason
    in `site/export.toml`).

## Rules that bite most often

- **Never hand-edit generated files.** Fix the authored source, re-run
  `uv run vitools sync`. CI fails on drift.
- **Display name:** no `Antigravity`/`Gemini`/`Claude`/`Cursor` prefix, no
  `Plugin`/`MCP` suffix.
- **`git_ref` follows `<slug>-v<version>`** for `uvx-git` tools and must match
  the version in both `vitool.toml` and `pyproject.toml`.
- **Standalone packages declare zero workspace dependencies** — only
  PyPI-resolvable version ranges (with upper bounds; see
  [docs/security.md](security.md)).
- **Every skill is claimed by exactly one tool or bundle** via a `[[skills]]`
  entry; orphan or doubly-claimed skills fail validation.
