# Contributing to ViTools

## How to contribute

- **Branch from `build/foundation`** (the integration branch). Never touch
  `main`; never push, tag, or rebase.
- **Small conventional commits** — one logical change per commit, messages in
  the form `type: description` (e.g. `docs: add contributor guides`).
- **No agent-attribution trailers** in commit messages, and never name
  individuals in public text (issues, PRs, docs, code comments). Public text
  speaks about the project only.
- Read [AGENTS.md](AGENTS.md) first — it records the authored-vs-generated
  boundary and the rules agents break most often.

## Definition of done

A change is done when the aggregate gate is green from the repo root:

```sh
uv run vitools check
```

(`check` runs ruff, ruff format --check, mypy over every `packages/*/src`,
pytest over the workspace, `validate --strict`, the generated-file drift
check, and `smoke --all` in one pass/fail table.) Equivalently, the explicit
per-step form:

```sh
uv lock --check && uv sync --all-packages && uv run ruff check . \
  && uv run ruff format --check . && uv run mypy packages/vitools-core/src \
  && uv run pytest packages/vitools-core && uv run vitools validate --strict --check-drift
```

## Code standards

- **Python 3.12**, full type hints, **mypy strict** on
  `packages/vitools-core/src` (and `packages/yt-md/src`), **ruff** clean
  (`ruff check` + `ruff format`).
- **Subprocess calls** take argument lists with a timeout, never
  `shell=True`; children are always killed on timeout or failure.
- **Logs go to stderr**, never stdout (stdout purity is smoke-tested for MCP
  servers).
- Distributable packages (`packages/*` except `vitools-core`) declare only
  PyPI-resolvable dependencies with upper bounds — no workspace sources.

## Hard rules

- **No secrets, personal emails, or home-folder paths in any file.**
  Credentials resolve from environment variables at runtime; manifests declare
  only env var *names*. `vitools validate` regex-scans the repository for
  credential patterns and fails naming the file.
- **Never hand-edit generated files** (`plugins/**`, marketplace catalogs,
  `adapters/configs/**`, `skills.sh.json`, `docs/catalog.md`, bundled schema
  copies). Fix the authored source and re-run `uv run vitools sync`.
- **Tests are never weakened** to make a gate pass. If a test encodes an
  outdated spec, change the spec deliberately and record the reason in
  [docs/decisions.md](docs/decisions.md).
- No symlinks anywhere in the tree.

## Where to start

- Review PR #1: [docs/reviewing-pr-1.md](docs/reviewing-pr-1.md) — the ten files that matter most, in reading order
- Add a tool: [docs/adding-a-tool.md](docs/adding-a-tool.md)
- Add a skill: [docs/adding-a-skill.md](docs/adding-a-skill.md)
- Add a harness: [docs/adding-a-harness.md](docs/adding-a-harness.md)
- Architecture: [docs/architecture.md](docs/architecture.md)
- Security model: [docs/security.md](docs/security.md)
