# Claude Code shim

All repository rules live in [AGENTS.md](AGENTS.md) — read it first and follow
it exactly. The authored/generated boundary, the command table, the
most-broken rules, and the definition of done there apply to every session in
this repository.

Quick reference:

- Validate: `uv run vitools validate --strict`
- List units: `uv run vitools list` (or `--json`)
- Regenerate derived files: `uv run vitools sync` (from M2) — never hand-edit
  generated files
- Full spec: [docs/vitools-rfc.md](docs/vitools-rfc.md); binding corrections:
  [docs/decisions.md](docs/decisions.md)
