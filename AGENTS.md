# ViTools agent rules

ViTools is a monorepo of multi-harness agent plugins, MCP servers, and portable
Agent Skills. One authored tool implementation installs natively across eight
harnesses; a deterministic generator (`vitools sync`) emits every
client-specific envelope. Read `docs/vitools-rfc.md` for the full spec and
`docs/decisions.md` for binding corrections to it.

## Authored vs generated (the most important rule)

People and agents edit ONLY the authored files. Never hand-edit a generated
file: fix the authored source and re-run `uv run vitools sync`.

| Authored (edit these) | Generated (never edit by hand) |
| :-- | :-- |
| `catalog.toml` | `plugins/**` |
| `packages/<tool>/**` incl. `vitool.toml` | marketplace catalogs (`.claude-plugin/marketplace.json`, `.cursor-plugin/marketplace.json`, `.agents/plugins/marketplace.json`) |
| `bundles/<bundle>/bundle.toml` | `adapters/configs/**` |
| `skills/<skill>/**` | `skills.sh.json` |
| `schemas/**` | `docs/catalog.md` |
| `docs/**`, `AGENTS.md`, workflows, `scripts/**` | `packages/vitools-core/src/vitools_core/schemas/**` (bundled schema copies; `sync` refreshes them from M2) |

## Commands

| Command | What it does |
| :-- | :-- |
| `uv run vitools validate [--strict]` | All static checks: schemas, versions, isolation, skills, ownership, symlinks, secrets, git refs, drift |
| `uv run vitools list [--json]` | List tools, bundles, and skills with versions and adapter targets |
| `uv run vitools sync` | Regenerate all generated files (lands in M2) |
| `uv run vitools new <name>` | Scaffold a new tool (lands in M3) |
| `uv run vitools clients [--client <id>]` | Real pinned harness clients against the generated files (round-2 M3); NEEDS network, isolated temp HOME, no credentials — separate from the offline `vitools check` |
| `uv run pytest packages/<pkg>` | Run a package's tests |
| `uv run ruff check .` / `uv run ruff format .` | Lint / format |
| `uv run mypy packages/vitools-core/src` | Type-check vitools-core (strict) |

## Rules agents break most often

1. Never hand-edit generated files (table above); CI fails on drift from M2.
2. SKILL.md: `---` on line 1; frontmatter `name` equals the folder name and
   matches `^[a-z0-9]+(-[a-z0-9]+)*$`; no top-level `version` key; description
   1-1024 chars in third person (no "you"/"your" — flagged in `--strict`);
   body <= 500 lines; file <= 24,000 bytes.
3. Every skill under `skills/` must be claimed by exactly one tool or bundle
   via a `[[skills]]` entry; slugs are unique across tools and bundles.
4. Distributable packages (`packages/*` except `vitools-core`) declare only
   PyPI-resolvable dependencies — no `[tool.uv.sources]` workspace entries.
5. `tool.version` in `vitool.toml` must equal `project.version` in the same
   package's `pyproject.toml`; for `uvx-git` tools `runtime.git_ref` must be
   `<tool>-v<version>`.
6. No symlinks anywhere in the tree; no secrets in any file (env vars only).
7. Reserved values (`node`, `rust`, `uvx-pypi`, `npx`, `streamable-http`) are
   schema-valid but not implemented yet — do not use them in new manifests.
8. Python: 3.12, full type hints, mypy strict on `packages/vitools-core/src`,
   ruff clean; subprocess calls take argument lists with a timeout, never
   `shell=True`; logs go to stderr.
9. Commits: small conventional commits on the milestone branch. Never push,
   tag, rebase, or touch `main`.

## Definition of done

A change is done when all of these exit 0 from the repo root:

```sh
uv lock --check && uv sync --all-packages && uv run ruff check . \
  && uv run ruff format --check . && uv run mypy packages/vitools-core/src \
  && uv run pytest packages/vitools-core && uv run vitools validate --strict
```

and `docs/STATUS.md` plus `docs/decisions.md` are updated.
