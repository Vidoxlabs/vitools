# ViTools

**Pre-release.** ViTools (`Vioxniv/vitools`) is an MIT-licensed monorepo of
multi-harness agent plugins, Model Context Protocol (MCP) servers, and portable
Agent Skills. A single tool implementation installs natively across Claude
Code, OpenAI Codex, Cursor, Mistral Vibe, Google Antigravity, OpenCode, and
generic MCP / Agent Skills clients.

Authors maintain only the LCD core — `packages/<tool>/`, `skills/<skill>/`,
`bundles/<bundle>/`, and `catalog.toml` — while `uv run vitools sync`
deterministically generates every harness-specific plugin bundle, marketplace
catalog, and standalone client config.

> **Status: pre-release. Installs do not work yet.** Until the repository is
> public and per-tool release tags (`<tool>-v<version>`) exist, the generated
> `uvx git+https://...` install commands cannot work for other people.

- Engineering specification: [docs/vitools-rfc.md](docs/vitools-rfc.md)
- Build status: [docs/STATUS.md](docs/STATUS.md)
- License: [MIT](LICENSE)
