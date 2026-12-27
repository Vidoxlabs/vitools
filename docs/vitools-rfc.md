<!-- Cleaned export of "ViTools Multi-Harness Monorepo Specification". Text is unchanged apart from repaired escapes, fences and numbering; two embedded images and inline citation markers were removed. Known errors are corrected in the build prompt, which takes precedence. -->

# ViTools Engineering Specification and Multi-Harness Architecture RFC

Vioxniv/vitools ("ViTools") is an MIT-licensed, monorepo-based plugin marketplace, Model Context Protocol (MCP) server suite, and portable Agent Skills repository engineered so a single tool implementation installs natively across Anthropic Claude Code, OpenAI Codex (CLI, IDE extension, ChatGPT Desktop, and ChatGPT Workspace marketplaces), Cursor, Mistral Vibe, Google Antigravity, OpenCode, and generic MCP or [Agent Skills](https://agentskills.io/specification) clients. To prevent business-logic duplication across divergent client wrappers, ViTools separates authored source code from client distribution envelopes: human or agent contributors maintain a **Least-Common-Denominator (LCD) Core**—standalone Python 3.12+ runtime packages under packages/<tool>/, procedural workflows under skills/<skill-name>/SKILL.md, and one declarative vitool.toml manifest per tool—while a deterministic compiler (vitools sync) emits all harness-specific plugin bundles under plugins/<tool>/, root marketplace catalogs, and standalone client configs under adapters/configs/.
This specification defines the late-December 2026 cross-harness interoperability baseline, details the Vioxniv/vitools workspace layout and vitool.toml schema, provides exact SKILL.md contracts and templates for three contributor meta-skills (create-vitool, sync-adapters, and validate-vitool), blueprints the inaugural yt-md tiered YouTube-to-Markdown and Roblox Luau research pipeline, and concludes with parallelizable coding-agent work orders.
Coding agents and maintainers implementing this specification must account for four documented cross-harness constraints as of December 2026:

1. **No single plugin manifest loads everywhere**: OpenAI Codex, Cursor, Mistral Vibe, and Google Antigravity parse the open [Agent Plugins](https://agent-plugins.org/specification) plugin.json standard, whereas Claude Code requires .claude-plugin/plugin.json plus .mcp.json, and Google Antigravity's native validator (agy plugin validate --strict) checks .antigravity-plugin/plugin.json plus mcp_config.json first. Furthermore, ChatGPT on the web consumes remote Streamable HTTP MCP servers (such as OpenAI Sites-hosted apps), while local stdio MCP tools like yt-md run on ChatGPT Desktop, Codex CLI, the Codex IDE extension, and all other local harnesses.
2. **Path-variable and symlink incompatibilities**: Cursor skips expanding Agent Plugins' ${PLUGIN_ROOT} and ${PLUGIN_DATA} variables inside mcp.json (requiring ${CURSOR_PLUGIN_ROOT} or path-independent commands), and third-party multi-agent package managers such as Devolutions UniGetUI refuse symbolic links and directory junctions inside plugin bundles. ViTools avoids both traps by launching Python MCP servers via immutable Git-subdirectory uvx commands and vending byte-verified file copies into plugins/<tool>/skills/.
3. **Cold-start and ASR timeout mismatches**: First-run uvx environment builds and multi-minute local Whisper transcriptions exceed OpenCode's 2-second uncached tool-setup wait window and Codex's 10-second startup_timeout_sec / 60-second tool_timeout_sec defaults unless generated client configs emit explicit timeout overrides.
4. **MCP Python SDK v2 breaking rename**: As of mcp 2.0.0 (released July 28, 2026), from mcp.server.fastmcp import FastMCP was removed rather than deprecated and raises ModuleNotFoundError; all ViTools Python MCP servers must target mcp>=2.2.0 (which incorporates late-September 2026 OAuth discovery security fixes), import MCPServer from mcp.server, and raise ToolError on execution failures.

## 1. Cross-Harness Plugin, Connector, and Skill Standards (Late 2026 State)

### 1.1 Verified Facts: Open Standards Baseline

Three vendor-neutral specifications establish the shared foundation across AI coding harnesses in late 2026, while leaving marketplace discovery, credential storage, and permission prompts to individual host clients.
The [**Agent Skills Specification**](https://agentskills.io/specification) (agentskills.io) defines a portable workflow unit as a folder named <skill-name>/ containing a SKILL.md file (YAML frontmatter starting strictly on line 1 with ---, followed by Markdown instructions) alongside optional scripts/, references/, and assets/ directories. Only two frontmatter fields are required across implementations: name (1–64 lowercase alphanumeric characters and single hyphens matching ^[a-z0-9]+(-[a-z0-9]+)*$, identical to the parent directory name) and description (1–1,024 characters stating both what the skill does and when to trigger it). Optional standard fields are license, compatibility (1–500 characters describing runtime prerequisites), metadata (a string-to-string map), and experimental allowed-tools. Although earlier Claude Code skill guides showed a top-level version key in SKILL.md frontmatter, production multi-harness repositories such as expo/skills report that strict Anthropic and OpenAI validators reject a top-level version field in SKILL.md, requiring skill versions to live inside metadata.version or the enclosing plugin.json. Skills rely on three-tier progressive disclosure: session startup loads only name and description (~100 tokens); task selection loads the SKILL.md body (recommended under 500 lines and 5,000 tokens); and execution loads references/ or invokes scripts/ on demand. In the surrounding ecosystem, Vercel Labs' [npx skills](https://github.com/vercel-labs/skills) CLI (skills.sh, v1.7.0 as of September 2026) treats GitHub repositories directly as skill registries, tracking project installs via .skills.json and skills-lock.json and grouping monorepo skills via a root skills.sh.json file.
The [**Agent Plugins Specification**](https://agent-plugins.org/specification) (agent-plugins.org, v1.0.0 published August 6, 2026; v1.1.0 adding portable hooks.json and top-level displayName) defines a self-contained directory layout for shipping Agent Skills and MCP servers together. An Agent Plugins 1.0.0 bundle places plugin.json and mcp.json at the plugin root alongside skills/<skill-name>/SKILL.md. Both JSON schemas are closed: under 1.0.0, plugin.json permits only $schema, name, version, description, author, homepage, repository, license, keywords, and extensions (reverse-domain namespaces such as com.openai, ai.mistral.vibe, com.google.antigravity, and com.github.copilot), rejecting custom path overrides like skills or mcpServers (and rejecting top-level displayName prior to 1.1.0). Likewise, mcp.json permits only $schema (whose version must match plugin.json) and mcpServers, requiring an explicit "type": "stdio" or "type": "streamable-http" on every server entry ("type": "http" fails Agent Plugins schema validation). If one MCP server fails to start or authenticate, conformant clients isolate the failure and still load the plugin's skills.
The **Model Context Protocol (**2026-07-28 **specification)** and official Python SDK mcp **v2.x** govern runtime tool execution. Local processes communicate over stdio, where stdout is strictly reserved for JSON-RPC messages and any stray print statement corrupts the wire stream, requiring all diagnostics to go to stderr. Remote services use stateless streamable-http (replacing deprecated 2024-11-05 HTTP+SSE) with mandatory OAuth Resource Server token validation for non-public data. Tools publish JSON input schemas, untrusted behavioral hints via ToolAnnotations (read_only_hint, destructive_hint, idempotent_hint, open_world_hint), and typed outputSchema definitions that populate machine-readable structuredContent alongside serialized text.

### 1.2 Harness-Specific Conventions Matrix

The matrix below contrasts verified manifest locations, discovery paths, instruction files, transport rules, and installation workflows across all target platforms.

| Dimension | Claude Code (Docs) | OpenAI Codex & ChatGPT (Docs) | Cursor (Docs) | Mistral Vibe (Docs) | Google Antigravity (Docs) | OpenCode & Generic Clients (Docs) |
| :---- | :---- | :---- | :---- | :---- | :---- | :---- |
| **Root Marketplace Catalog** | .claude-plugin/marketplace.json 1 | .agents/plugins/marketplace.json (also imports .claude-plugin/marketplace.json) 39 | .cursor-plugin/marketplace.json 13 | None (loads Agent Plugins directories directly) 4 | None in repo (Antigravity Marketplace or .agents/plugins/<id>) 41 | skills.sh.json for npx skills; opencode.jsonc for OpenCode 31 |
| **Per-Plugin Manifest Precedence** | .claude-plugin/plugin.json (name required; components must sit at plugin root, never inside .claude-plugin/) 44 | .codex-plugin/plugin.json (with optional .app.json for ChatGPT Apps) OR Agent Plugins plugin.json 39 | .cursor-plugin/plugin.json -> .claude-plugin/plugin.json -> root plugin.json 10 | Root plugin.json with Agent Plugins 1.0.0 $schema (extensions["ai.mistral.vibe"]); adapts single foreign marker 4 | .antigravity-plugin/plugin.json (https://antigravity.google/schemas/v1/plugin.json) -> root plugin.json 5 | Agent Plugins 1.0.0 / 1.1.0 plugin.json; .opencode/plugins/ for TS/JS server plugins 32 |
| **Bundled Plugin MCP File** | .mcp.json (${CLAUDE_PLUGIN_ROOT}, ${CLAUDE_PLUGIN_DATA}, ${CLAUDE_PROJECT_DIR}) 44 | .mcp.json (via "mcpServers": "./.mcp.json" in .codex-plugin) or mcp.json (Agent Plugins) 10 | mcp.json or .mcp.json (${CURSOR_PLUGIN_ROOT}; does not expand ${PLUGIN_ROOT}) 13 | mcp.json (Agent Plugins 1.0.0 schema; max 20 servers; sets PLUGIN_ROOT & PLUGIN_DATA) 4 | mcp_config.json (${PLUGIN_ROOT}, ${PLUGIN_DATA}, timeoutSeconds) 10 | mcp.json (Agent Plugins 1.0.0 / 1.1.0) 32 |
| **Standalone MCP Config Path** | .mcp.json (project) & ~/.claude.json (user) 36 | .codex/config.toml (trusted project) & ~/.codex/config.toml ([mcp_servers.<id>]) 12 | .cursor/mcp.json & ~/.cursor/mcp.json 51 | .vibe/config.toml, ~/.vibe/config.toml, ~/.vibe/config.d/*.toml ([[mcp_servers]]) 47 | .agents/mcp_config.json (trusted workspace) & ~/.gemini/config/mcp_config.json 36 | opencode.json(c) & ~/.config/opencode/opencode.jsonc (mcp.servers.<id>) 19 |
| **Skill Discovery Paths (Project / Global)** | .claude/skills/ / ~/.claude/skills/ (follows symlinks; ignores .agents/skills/) 56 | .agents/skills/ (walked CWD to root), .codex/skills/ / ~/.agents/skills/, ~/.codex/skills/ 26 | .agents/skills/, .cursor/skills/, .claude/skills/, .codex/skills/ (only ~/.cursor/skills cloud-syncs) 58 | .vibe/skills/, .agents/skills/ / ~/.vibe/skills/, ~/.agents/skills/, skill_paths 47 | .agents/skills/ / ~/.gemini/config/skills/ (App), ~/.gemini/antigravity-cli/skills/ (agy) 36 | .opencode/skills/, .claude/skills/, .agents/skills/, ~/.config/opencode/skills/ 60 |
| **Persistent Rules / Instructions** | CLAUDE.md 26 | AGENTS.md (workspace overrides global; byte-capped) 62 | AGENTS.md or .cursor/rules/*.mdc (alwaysApply, globs, description) 64 | AGENTS.md, .vibe/prompts/, instructions key in config.toml 47 | ~/.gemini/GEMINI.md, .agents/rules/ (12,000-char cap), plugin rules/AGENTS.md 42 | Global & project AGENTS.md, opencode.jsonc instructions 67 |
| **Transports, Hooks & Legacy Notes** | stdio, http, sse; hooks/hooks.json & JS mods; bin/ added to Bash PATH 36 | stdio (CLI/IDE/Desktop), Streamable HTTP (Web/all); hooks.json (features.codex_hooks = true) 12 | stdio, Streamable HTTP; hooks/hooks.json (requires explicit hook wiring script on CLI) 13 | stdio, http, streamable-http; ai.mistral.vibe/hooks.toml; legacy .vibe/tools/*.py retired 47 | stdio, Streamable HTTP (serverUrl/url; no legacy SSE); hooks.json; MCP Apps (ui://) 36 | local (stdio, command string array) & remote (Streamable HTTP); MCP Skills extension 19 |
| **Primary Install & Update UX** | claude plugin marketplace add Vioxniv/vitools then claude plugin install <id>@vitools 38 | codex plugin marketplace add https://github.com/Vioxniv/vitools then codex plugin add <id>@vitools 14 | Team Marketplace import (Teams/Enterprise), ~/.cursor/plugins/local/<id> (Free/Pro), or cursor:// deeplink 52 | Native Agent Plugins folder, /vibe:import, or vibe mcp add / ~/.vibe/config.d/*.toml 4 | Place in .agents/plugins/<id> or ~/.gemini/config/plugins/<id>, agy mcp add 36 | npx skills add Vioxniv/vitools --skill <id>, opencode mcp add <id> -- uvx ... 19 |

### 1.3 Design Recommendations and Architectural Trade-Offs: LCD Core vs. Adapter Layers

Shipping a single repository that feels native across all six harnesses requires drawing a hard compile-time boundary between authored business logic and generated client wrappers. Under the ViTools compilation model, human or agent authors touch only three canonical artifacts—packages/<tool>/ (pure Python domain logic plus thin CLI and MCP stdio entrypoints), skills/<skill-name>/SKILL.md (portable procedural runbooks), and packages/<tool>/vitool.toml—while vitools sync deterministically emits every client-specific manifest, catalog, and configuration snippet.
Achieving peaceful coexistence inside a single generated plugins/<tool>/ folder requires resolving a non-obvious marker collision in Mistral Vibe. Vibe automatically adapts foreign plugin directories carrying .claude-plugin/plugin.json or .codex-plugin/plugin.json, *except* when a directory contains markers for more than one foreign format—in which case Vibe refuses to load the folder unless a root plugin.json declaring the Agent Plugins 1.0.0 $schema (https://agent-plugins.org/schemas/1.0.0/plugin.schema.json) is present to take precedence. Because Google Antigravity reads .antigravity-plugin/plugin.json before root plugin.json, Cursor reads .cursor-plugin/plugin.json before .claude-plugin/plugin.json and root plugin.json, Claude Code reads .claude-plugin/plugin.json, and Codex reads .codex-plugin/plugin.json or root plugin.json, generating an Agent Plugins 1.0.0 root plugin.json and mcp.json alongside all four dot-folder manifests enables one unified plugins/<tool>/ directory to load without conflict across every client. Additionally, because Cursor currently restricts GitHub repository Team Marketplace imports to Teams and Enterprise plans (limiting Teams plans to 1 team marketplace), vitools sync also generates standalone cursor://anysphere.cursor-deeplink/mcp/install links and local copy instructions (~/.cursor/plugins/local/<tool>) so individual Cursor Free and Pro users enjoy one-click setup.
For runtime process execution, ViTools standardizes on bare command = "uvx" with args = ["--from", "git+https://github.com/Vioxniv/vitools.git@<tag>#subdirectory=packages/<tool>", "<mcp-binary>"] rather than ${PLUGIN_ROOT} wrapper scripts. This single choice eliminates three cross-platform failure modes simultaneously: Cursor's omission of ${PLUGIN_ROOT} expansion in mcp.json, Mistral Vibe v2.26.0's Windows path-splitting bug when command contains backslashes or spaces (GitHub issue #536), and user friction from missing local Python virtual environments. When contributors test uncommitted local changes during development, vitools configs --local emits uv run --directory <abs-repo-path> --package vitools-<tool> <mcp-binary> overrides for local session testing without altering committed manifests.
Within SKILL.md files, ViTools enforces unprefixed tool references and task-descriptive directory slugs. Because harnesses namespace plugin tools differently—Claude Code and Mistral Vibe prefix skills with <plugin>:<skill>, Vibe derives tool namespaces with underscores (yt_md), Cursor prefixes approval prompts with plugin-<plugin>-<server>, and Antigravity prefixes bundled tools with <plugin>_<tool>—skills must always refer to MCP tools by their canonical unprefixed name (yt_transcribe) and server (yt-md). Equally important, because Codex CLI (v0.176.0+) omits skill descriptions from the initial context window by default (omit_skill_descriptions = true) and caps the initial skill listing at 2% of the context window (or 8,000 characters when unknown), skill directory names must be self-describing action slugs (roblox-video-miner, create-vitool) so implicit name-matching still triggers reliably.
Finally, every ViTools skill and generated MCP configuration must respect the strictest intersection of context size caps and runtime timeouts across all supported hosts. While the Agent Skills specification recommends keeping SKILL.md under 500 lines and 5,000 tokens (description ≤1,024 characters), expo/skills documents that Google Antigravity truncates SKILL.md bodies at 24,000 bytes, Claude Code truncates combined skill listing text at 1,536 characters, and strict third-party MCP catalogs such as Hedge Layer's Bring-Your-Own-MCP profile reject tool inputSchema or outputSchema payloads larger than 16 KiB or tool names longer than 44 characters. On the execution clock side, OpenCode waits at most 2 seconds for an uncached MCP server to finish startup before proceeding without its tools, Codex defaults to a 10-second startup_timeout_sec and 60-second tool_timeout_sec, Claude Code defaults MCP_TIMEOUT to 30 seconds (and 60 seconds for remote MCP tool calls), Mistral Vibe defaults MCP calls to 60 seconds, and Google Antigravity defaults timeoutSeconds to 180 seconds per tool call and 300 seconds to connect.
To prevent silent tool omissions or mid-transcription timeouts, vitool.toml requires explicit startup_timeout_seconds (default 60) and timeout_seconds (600 for yt-md) fields, which vitools sync maps to Codex's startup_timeout_sec and tool_timeout_sec, Antigravity's timeoutSeconds, and OpenCode's millisecond timeout (noting in docs/install.md that older OpenCode v1.1.21 releases tracked in issue #8701 also require global timeout configuration for multi-minute tools). Additionally, to avoid the severe context-window duplication reported by Cursor users when identical skills exist simultaneously in .agents/skills/, .claude/skills/, and .cursor/skills/, ViTools keeps canonical skills in a single top-level skills/<skill-name>/ directory—indexed natively by npx skills and skills.sh.json
—and vendors clean file copies only into plugins/<tool>/skills/, omitting redundant hidden skill directories at the monorepo root.

## 2. Monorepo Architecture and Directory Layout for Vioxniv/vitools

### 2.1 Scalable Repository File Tree

The Vioxniv/vitools repository uses an Astral uv workspace at the root for unified lockfile management (uv.lock), formatting, and test orchestration across all Python packages, while keeping each distributable package under packages/<tool>/ completely self-contained so external users can execute it from GitHub via uvx without cloning the workspace. Generated plugin bundles and root marketplace catalogs are committed to version control (guarded by CI drift checks) so GitHub-native marketplace installers (claude plugin marketplace add, codex plugin marketplace add, Cursor Team Marketplace GitHub import, and npx skills add) work directly against Vioxniv/vitools with zero client-side compilation.
```text
vitools/
├── LICENSE # MIT License (applies across all packages, plugins, and skills)
├── README.md # Multi-harness quickstart & catalog overview
├── AGENTS.md # Repo-wide agent rules (Codex, Cursor, Vibe, OpenCode, Antigravity)
├── CLAUDE.md # Thin shim referencing AGENTS.md conventions for Claude Code
├── .python-version # Pinned development Python (3.12)
├── pyproject.toml # uv workspace root ([tool.uv.workspace] members = ["packages/*"])
├── uv.lock # Unified cross-platform workspace lockfile
├── skills.sh.json # skills.sh / npx skills registry grouping manifest
├── .claude-plugin/
│ └── marketplace.json # [GENERATED] Claude Code marketplace catalog ("vitools")
├── .cursor-plugin/
│ └── marketplace.json # [GENERATED] Cursor marketplace catalog ("vitools")
├── .agents/
│ └── plugins/
│ └── marketplace.json # [GENERATED] OpenAI Codex / ChatGPT marketplace catalog ("vitools")
├── schemas/
│ ├── vitool.schema.json # JSON Schema (Draft 2020-12) validating vitool.toml
│ └── yt-md-note.schema.json # JSON Schema validating yt-md output Markdown YAML frontmatter
├── scripts/
│ └── ci_verify.py # Thin CI wrapper invoking uv run vitools validate & smoke
├── packages/
│ ├── vitools-core/ # Maintainer CLI: vitools new|sync|validate|smoke|configs
│ │ ├── pyproject.toml
│ │ ├── src/
│ │ │ └── vitools_core/
│ │ │ ├── __init__.py
│ │ │ ├── cli.py # Entrypoint for uv run vitools ...
│ │ │ ├── manifest.py # tomllib + Draft 2020-12 validator for vitool.toml
│ │ │ ├── generator.py # Deterministic compiler -> plugins/, marketplaces, adapters/configs/
│ │ │ ├── scaffold.py # vitools new <name> package & skill scaffolder
│ │ │ ├── validator.py # Schema, frontmatter, symlink, secret, isolation & drift checks
│ │ │ └── smoke.py # Live stdio JSON-RPC handshake, stdout purity & CLI exit checks
│ │ └── tests/
│ └── yt-md/ # Inaugural ViTool runtime package (zero internal workspace deps)
│ ├── vitool.toml # Canonical ViTools tool manifest (Single Source of Truth)
│ ├── pyproject.toml # Standalone PEP 621 package (vitools-yt-md) with platform markers
│ ├── assets/
│ │ ├── logo.png # Standard 512x512 square icon
│ │ └── logo-antigravity.png # 512x512 icon with ~10% transparent padding for Antigravity
│ ├── src/
│ │ └── yt_md/
│ │ ├── __init__.py
│ │ ├── models.py # Pydantic v2 input/output models & frontmatter contract
│ │ ├── errors.py # Typed YtMdError taxonomy & CLI exit-code map
│ │ ├── urls.py # Strict YouTube URL / 11-char video_id parser
│ │ ├── captions.py # Tier 1: youtube-transcript-api >=1.2.6 instance adapter
│ │ ├── media.py # Tier 2: yt-dlp[default] + yt-dlp-ejs metadata & ephemeral WAV
│ │ ├── asr.py # Tier 3: mlx-whisper (darwin/arm64) & faster-whisper (int8+VAD)
│ │ ├── formatter.py # Chapter-aligned Markdown & untrusted-boundary renderer
│ │ ├── pipeline.py # Tier orchestrator, path containment & SHA-256 disk cache
│ │ ├── doctor.py # Runtime readiness inspector (ffmpeg, deno/node, ASR backends)
│ │ ├── cli.py # yt-md CLI entrypoint
│ │ └── mcp_server.py # yt-md-mcp MCP Python SDK v2 (MCPServer) stdio server
│ └── tests/
│ ├── fixtures/
│ ├── test_urls.py
│ ├── test_pipeline_tiers.py
│ ├── test_formatter_security.py
│ └── test_mcp_contract.py
├── skills/ # Canonical authored Agent Skills (indexed by npx skills / skills.sh)
│ ├── create-vitool/
│ │ ├── SKILL.md
│ │ ├── agents/
│ │ │ └── openai.yaml
│ │ ├── references/
│ │ │ ├── manifest-contract.md
│ │ │ └── mcp-v2-rules.md
│ │ └── assets/
│ │ ├── vitool.toml.tmpl
│ │ └── mcp_server.py.tmpl
│ ├── sync-adapters/
│ │ ├── SKILL.md
│ │ ├── agents/
│ │ │ └── openai.yaml
│ │ └── references/
│ │ └── adapter-mapping-matrix.md
│ ├── validate-vitool/
│ │ ├── SKILL.md
│ │ ├── agents/
│ │ │ └── openai.yaml
│ │ └── references/
│ │ └── harness-validation-rules.md
│ ├── yt-md/
│ │ ├── SKILL.md
│ │ ├── agents/
│ │ │ └── openai.yaml
│ │ └── references/
│ │ └── cli-and-mcp-parameters.md
│ └── roblox-video-miner/
│ ├── SKILL.md
│ ├── agents/
│ │ │ └── openai.yaml
│ ├── references/
│ │ └── luau-2026-modernization.md
│ └── assets/
│ └── roblox-research-note.md.tmpl
├── plugins/ # [GENERATED] Multi-harness distributable plugin bundles
│ ├── yt-md/
│ │ ├── .generated.sha256 # Deterministic integrity manifest verified in CI
│ │ ├── plugin.json # Agent Plugins 1.0.0 manifest (Mistral Vibe, Codex, Cursor, Copilot)
│ │ ├── mcp.json # Agent Plugins 1.0.0 MCP config ("type": "stdio")
│ │ ├── .mcp.json # Claude Code, Codex native & Cursor MCP config
│ │ ├── mcp_config.json # Google Antigravity MCP config (timeoutSeconds: 600)
│ │ ├── .claude-plugin/
│ │ │ └── plugin.json # Claude Code manifest
│ │ ├── .codex-plugin/
│ │ │ └── plugin.json # OpenAI Codex / ChatGPT native manifest
│ │ ├── .cursor-plugin/
│ │ │ └── plugin.json # Cursor Marketplace manifest
│ │ ├── .antigravity-plugin/
│ │ │ └── plugin.json # Google Antigravity strict manifest
│ │ ├── assets/
│ │ │ ├── logo.png
│ │ │ └── logo-antigravity.png
│ │ ├── skills/ # Vendored file copies (zero symlinks) of yt-md & roblox-video-miner
│ │ │ ├── yt-md/
│ │ │ └── roblox-video-miner/
│ │ └── README.md
│ └── vitools-meta/ # [GENERATED] Skills-only contributor plugin bundling meta-skills
│ ├── .generated.sha256
│ ├── plugin.json
│ ├── .claude-plugin/
│ │ └── plugin.json
│ ├── .codex-plugin/
│ │ └── plugin.json
│ ├── .cursor-plugin/
│ │ └── plugin.json
│ ├── .antigravity-plugin/
│ │ └── plugin.json
│ ├── assets/
│ │ ├── logo.png
│ │ └── logo-antigravity.png
│ ├── skills/
│ │ ├── create-vitool/
│ │ ├── sync-adapters/
│ │ └── validate-vitool/
│ └── README.md
├── adapters/
│ └── configs/ # [GENERATED] Standalone MCP configs & Cursor deeplinks
│ ├── claude-code.mcp.json
│ ├── codex.config.toml
│ ├── cursor.mcp.json
│ ├── cursor-deeplinks.md
│ ├── mistral-vibe.config.toml # Drop-in fragment for ~/.vibe/config.d/vitools.toml
│ ├── antigravity.mcp_config.json
│ └── opencode.jsonc
├── docs/
│ ├── vitools-rfc.md # This engineering specification
│ ├── install.md # Per-harness installation & verification runbook
│ └── security.md # Trust boundaries, untrusted output isolation & SBOM policy
└── .github/
└── workflows/
├── ci.yml # Lint, drift check, unit tests & MCP smoke across macOS/Linux/Windows
└── release.yml # Tag verification, CycloneDX 1.5 SBOM, SHA-256 digests, GitHub Release
```

### 2.2 Canonical ViTools Tool Manifest (vitool.toml) and JSON Schema

ViTools uses TOML (vitool.toml) for its canonical tool manifest so authors can document platform environment markers and trust boundaries inline with comments, parse manifests natively via Python 3.12's standard-library tomllib, maintain visual consistency with pyproject.toml, Codex config.toml, and Mistral Vibe config.toml, and validate parsed dictionaries directly against JSON Schema Draft 2020-12 (schemas/vitool.schema.json).
The complete packages/yt-md/vitool.toml manifest illustrates every section of the canonical contract:

```
schema_version = "1.0"

[tool]
name = "yt-md"
display_name = "YouTube to Markdown"
version = "0.1.0"
short_description = "Tiered YouTube-to-Markdown transcription with local Whisper fallback"
description = "Tiered YouTube-to-Markdown transcription and Roblox research mining tool (captions-first via youtube-transcript-api with local yt-dlp and MLX/Faster-Whisper fallback)."
license = "MIT"
category = "Developer Tools"
keywords = ["youtube", "transcription", "markdown", "whisper", "mlx", "roblox", "luau"]
homepage = "https://github.com/Vioxniv/vitools/tree/main/packages/yt-md"
repository = "https://github.com/Vioxniv/vitools"
logo = "assets/logo.png"
antigravity_logo = "assets/logo-antigravity.png"
brand_color = "#FF0033"
suggested_prompts = [
  "Transcribe https://www.youtube.com/watch?v=dQw4w9WgXcQ into ./notes/transcripts",
  "Mine this Roblox dev tutorial video into strict 2026 Luau implementation notes",
  "Run yt_doctor to verify local Whisper, ffmpeg, and JS runtime readiness"
]

[author]
name = "Vioxniv"
url = "https://github.com/Vioxniv"

[runtime]
language = "python"
requires_python = ">=3.12"
package_name = "vitools-yt-md"
package_dir = "packages/yt-md"
launch_strategy = "uvx-git" # "uvx-git" | "uvx-pypi" | "npx" | "local-uv" | "none"
git_repo = "https://github.com/Vioxniv/vitools.git"
git_ref = "v0.1.0"

[runtime.system_dependencies]
optional_binaries = [
  { name = "ffmpeg", purpose = "Required for Tier 2 yt-dlp audio extraction and WAV post-processing", check_cmd = ["ffmpeg", "-version"] },
  { name = "deno", purpose = "Default JS runtime for yt-dlp-ejs YouTube challenge solving (node, quickjs, or bun also accepted)", check_cmd = ["deno", "--version"] }
]

[runtime.platforms.macos_arm64]
marker = "sys_platform == 'darwin' and platform_machine == 'arm64'"
asr_backend = "mlx-whisper"
default_model = "mlx-community/whisper-large-v3-turbo"

[runtime.platforms.default_cpu_cuda]
marker = "sys_platform != 'darwin' or platform_machine != 'arm64'"
asr_backend = "faster-whisper"
default_model = "large-v3-turbo"
compute_type = "int8"

[entrypoints.cli]
binary = "yt-md"
module = "yt_md.cli:main"

[entrypoints.mcp]
server_name = "yt-md"
binary = "yt-md-mcp"
module = "yt_md.mcp_server:main"
transport = "stdio"
startup_timeout_seconds = 60
timeout_seconds = 600
tools = ["yt_transcribe", "yt_metadata", "yt_doctor"]

[permissions]
network_outbound = ["www.youtube.com", "youtubei.googleapis.com", "huggingface.co"]
filesystem_read = ["workspace", "tempdir", "huggingface_cache"]
filesystem_write = ["workspace_output_dir", "tempdir", "huggingface_cache"]
executes_subprocesses = ["ffmpeg", "ffprobe", "deno", "node", "qjs", "bun"]
secrets_required = []
secrets_optional = ["YT_MD_PROXY_URL", "YT_MD_WEBSHARE_USER", "YT_MD_WEBSHARE_PASS", "HF_TOKEN"]
untrusted_output = true
capabilities = ["Read", "Write"]

[[skills]]
name = "yt-md"
path = "skills/yt-md"
role = "tool-usage"

[[skills]]
name = "roblox-video-miner"
path = "skills/roblox-video-miner"
role = "domain-workflow"

[adapters]
targets = ["claude-code", "codex", "cursor", "mistral-vibe", "antigravity", "opencode", "agent-plugins"]
```

To catch naming or structural violations before any adapter is generated, schemas/vitool.schema.json enforces all cross-harness constraints—including Google Antigravity's strict rule prohibiting displayName from starting with "Antigravity", "Gemini", "Claude", or "Cursor" or ending with "Plugin" or "MCP" (note that Antigravity plugin manifests do not include a permissions field, as Antigravity enforces permissions user-side; [permissions] in vitool.toml feeds Codex capabilities, docs/security.md, and ViTools' static auditor):

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://raw.githubusercontent.com/Vioxniv/vitools/main/schemas/vitool.schema.json",
  "title": "ViTools Canonical Tool Manifest (vitool.toml)",
  "type": "object",
  "required": ["schema_version", "tool", "author", "runtime", "entrypoints", "permissions", "adapters"],
  "additionalProperties": false,
  "properties": {
    "schema_version": { "type": "string", "const": "1.0" },
    "tool": {
      "type": "object",
      "required": ["name", "display_name", "version", "description", "license", "category"],
      "additionalProperties": false,
      "properties": {
        "name": { "type": "string", "pattern": "^[a-z0-9]+(-[a-z0-9]+)*$", "maxLength": 64 },
        "display_name": {
          "type": "string",
          "minLength": 2,
          "maxLength": 80,
          "not": { "pattern": "^(Antigravity|Gemini|Claude|Cursor)\\b|\\b(Plugin|MCP)$" }
        },
        "version": { "type": "string", "pattern": "^(0|[1-9]\\d*)\\.(0|[1-9]\\d*)\\.(0|[1-9]\\d*)(?:-[0-9A-Za-z.-]+)?(?:\\+[0-9A-Za-z.-]+)?$" },
        "short_description": { "type": "string", "maxLength": 125 },
        "description": { "type": "string", "minLength": 10, "maxLength": 1024 },
        "license": { "type": "string", "const": "MIT" },
        "category": { "type": "string" },
        "keywords": { "type": "array", "items": { "type": "string" }, "maxItems": 16 },
        "homepage": { "type": "string", "format": "uri" },
        "repository": { "type": "string", "format": "uri" },
        "logo": { "type": "string" },
        "antigravity_logo": { "type": "string" },
        "brand_color": { "type": "string", "pattern": "^#[0-9A-Fa-f]{6}$" },
        "suggested_prompts": { "type": "array", "items": { "type": "string" }, "maxItems": 3 }
      }
    },
    "author": {
      "type": "object",
      "required": ["name"],
      "additionalProperties": false,
      "properties": {
        "name": { "type": "string" },
        "email": { "type": "string", "format": "email" },
        "url": { "type": "string", "format": "uri" }
      }
    },
    "runtime": {
      "type": "object",
      "required": ["language", "package_name", "package_dir", "launch_strategy"],
      "additionalProperties": false,
      "properties": {
        "language": { "type": "string", "enum": ["python", "node", "rust", "skills-only"] },
        "requires_python": { "type": "string" },
        "requires_node": { "type": "string" },
        "package_name": { "type": "string" },
        "package_dir": { "type": "string" },
        "launch_strategy": { "type": "string", "enum": ["uvx-git", "uvx-pypi", "npx", "local-uv", "none"] },
        "git_repo": { "type": "string", "format": "uri" },
        "git_ref": { "type": "string" },
        "system_dependencies": { "type": "object" },
        "platforms": { "type": "object" }
      }
    },
    "entrypoints": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "cli": {
          "type": "object",
          "required": ["binary", "module"],
          "additionalProperties": false,
          "properties": {
            "binary": { "type": "string" },
            "module": { "type": "string" }
          }
        },
        "mcp": {
          "type": "object",
          "required": ["server_name", "binary", "module", "transport"],
          "additionalProperties": false,
          "properties": {
            "server_name": { "type": "string", "pattern": "^[a-z0-9]+(-[a-z0-9]+)*$" },
            "binary": { "type": "string" },
            "module": { "type": "string" },
            "transport": { "type": "string", "enum": ["stdio", "streamable-http"] },
            "startup_timeout_seconds": { "type": "integer", "minimum": 5, "default": 60 },
            "timeout_seconds": { "type": "integer", "minimum": 10, "default": 300 },
            "tools": { "type": "array", "items": { "type": "string", "pattern": "^[a-zA-Z0-9_-]{1,44}$" } }
          }
        }
      }
    },
    "permissions": {
      "type": "object",
      "required": ["network_outbound", "filesystem_read", "filesystem_write", "executes_subprocesses", "untrusted_output", "capabilities"],
      "additionalProperties": false,
      "properties": {
        "network_outbound": { "type": "array", "items": { "type": "string" } },
        "filesystem_read": { "type": "array", "items": { "type": "string" } },
        "filesystem_write": { "type": "array", "items": { "type": "string" } },
        "executes_subprocesses": { "type": "array", "items": { "type": "string" } },
        "secrets_required": { "type": "array", "items": { "type": "string" } },
        "secrets_optional": { "type": "array", "items": { "type": "string" } },
        "untrusted_output": { "type": "boolean" },
        "capabilities": {
          "type": "array",
          "items": { "type": "string", "enum": ["Read", "Write", "Interactive"] }
        }
      }
    },
    "skills": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["name", "path", "role"],
        "additionalProperties": false,
        "properties": {
          "name": { "type": "string", "pattern": "^[a-z0-9]+(-[a-z0-9]+)*$", "maxLength": 64 },
          "path": { "type": "string" },
          "role": { "type": "string", "enum": ["tool-usage", "domain-workflow", "meta-authoring"] }
        }
      }
    },
    "adapters": {
      "type": "object",
      "required": ["targets"],
      "additionalProperties": false,
      "properties": {
        "targets": {
          "type": "array",
          "items": {
            "type": "string",
            "enum": ["claude-code", "codex", "cursor", "mistral-vibe", "antigravity", "opencode", "agent-plugins"]
          }
        }
      }
    }
  }
}
```

### 2.3 Generated Harness Manifests and Client Configurations

Running uv run vitools sync translates packages/yt-md/vitool.toml into the exact JSON and TOML envelopes expected by each client.
For **Agent Plugins** 1.0.0 **hosts** (Mistral Vibe, OpenAI Codex, Cursor, and VS Code Copilot), vitools sync writes plugins/yt-md/plugin.json and plugins/yt-md/mcp.json, strictly limiting top-level plugin.json keys to the closed 1.0.0 set ($schema, name, version, description, author, homepage, repository, license, keywords, extensions) so strict 1.0.0 validators never encounter disallowed top-level fields:

```json
{
  "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
  "name": "yt-md",
  "version": "0.1.0",
  "description": "Tiered YouTube-to-Markdown transcription and Roblox research mining tool (captions-first via youtube-transcript-api with local yt-dlp and MLX/Faster-Whisper fallback).",
  "author": {
    "name": "Vioxniv",
    "url": "https://github.com/Vioxniv"
  },
  "homepage": "https://github.com/Vioxniv/vitools/tree/main/packages/yt-md",
  "repository": "https://github.com/Vioxniv/vitools",
  "license": "MIT",
  "keywords": ["youtube", "transcription", "markdown", "whisper", "mlx", "roblox", "luau"],
  "extensions": {
    "ai.mistral.vibe": {
      "toolNamespace": "yt_md"
    },
    "com.openai": {
      "displayName": "YouTube to Markdown",
      "category": "Developer Tools",
      "capabilities": ["Read", "Write"],
      "defaultPrompt": [
        "Transcribe https://www.youtube.com/watch?v=dQw4w9WgXcQ into ./notes/transcripts",
        "Mine this Roblox dev tutorial video into strict 2026 Luau implementation notes",
        "Run yt_doctor to verify local Whisper, ffmpeg, and JS runtime readiness"
      ]
    },
    "com.google.antigravity": {}
  }
}
```

```json
{
  "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
  "mcpServers": {
    "yt-md": {
      "type": "stdio",
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/Vioxniv/vitools.git@v0.1.0#subdirectory=packages/yt-md",
        "yt-md-mcp"
      ]
    }
  }
}
```

For **Google Antigravity**, vitools sync writes plugins/yt-md/.antigravity-plugin/plugin.json (which Antigravity prioritizes over root plugin.json, supplying the Marketplace-required displayName, logo, and suggestedPrompts) alongside plugins/yt-md/mcp_config.json with timeoutSeconds: 600:

```json
{
  "$schema": "https://antigravity.google/schemas/v1/plugin.json",
  "name": "yt-md",
  "displayName": "YouTube to Markdown",
  "version": "0.1.0",
  "description": "Tiered YouTube-to-Markdown transcription and Roblox research mining tool (captions-first via youtube-transcript-api with local yt-dlp and MLX/Faster-Whisper fallback).",
  "logo": "assets/logo-antigravity.png",
  "author": {
    "name": "Vioxniv",
    "url": "https://github.com/Vioxniv"
  },
  "suggestedPrompts": [
    "Transcribe https://www.youtube.com/watch?v=dQw4w9WgXcQ into ./notes/transcripts",
    "Mine this Roblox dev tutorial video into strict 2026 Luau implementation notes",
    "Run yt_doctor to verify local Whisper, ffmpeg, and JS runtime readiness"
  ]
}
```

```json
{
  "mcpServers": {
    "yt-md": {
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/Vioxniv/vitools.git@v0.1.0#subdirectory=packages/yt-md",
        "yt-md-mcp"
      ],
      "timeoutSeconds": 600
    }
  }
}
```

For **Claude Code, OpenAI Codex native plugins, and Cursor**, vitools sync emits .claude-plugin/plugin.json, .codex-plugin/plugin.json (including the interface block with shortDescription ≤125 characters, capabilities, brandColor, and defaultPrompt), .cursor-plugin/plugin.json, and shared plugins/yt-md/.mcp.json, plus the three root marketplace catalogs (.claude-plugin/marketplace.json, .agents/plugins/marketplace.json, and .cursor-plugin/marketplace.json) and root skills.sh.json:

```json
{
  "$schema": "https://json.schemastore.org/claude-marketplace.json",
  "name": "vitools",
  "description": "ViTools multi-harness agent plugins, MCP servers, and skills monorepo.",
  "version": "0.1.0",
  "owner": { "name": "Vioxniv" },
  "plugins": [
    {
      "name": "yt-md",
      "source": "./plugins/yt-md",
      "description": "Tiered YouTube-to-Markdown transcription and Roblox research mining tool.",
      "version": "0.1.0",
      "category": "developer-tools",
      "tags": ["youtube", "transcription", "markdown", "whisper", "mlx", "roblox", "luau"],
      "strict": true
    },
    {
      "name": "vitools-meta",
      "source": "./plugins/vitools-meta",
      "description": "Contributor meta-skills for scaffolding, validating, and syncing ViTools packages.",
      "version": "0.1.0",
      "category": "developer-tools",
      "tags": ["vitools", "scaffolding", "mcp", "skills"],
      "strict": true
    }
  ]
}
```

```json
{
  "name": "vitools",
  "interface": { "displayName": "ViTools Marketplace" },
  "plugins": [
    {
      "name": "yt-md",
      "source": { "source": "local", "path": "./plugins/yt-md" },
      "policy": { "installation": "AVAILABLE", "authentication": "ON_INSTALL" },
      "category": "Developer Tools"
    },
    {
      "name": "vitools-meta",
      "source": { "source": "local", "path": "./plugins/vitools-meta" },
      "policy": { "installation": "AVAILABLE", "authentication": "ON_INSTALL" },
      "category": "Developer Tools"
    }
  ]
}
```

For users who prefer standalone MCP server registration without installing full marketplace plugins, vitools sync writes ready-to-copy snippets under adapters/configs/. For **OpenAI Codex** (adapters/configs/codex.config.toml), it emits [mcp_servers.yt-md] with explicit cold-start and Whisper timeouts plus forwarded optional environment variable names (env_vars) so credentials never appear in config.toml:

```
[mcp_servers.yt-md]
command = "uvx"
args = ["--from", "git+https://github.com/Vioxniv/vitools.git@v0.1.0#subdirectory=packages/yt-md", "yt-md-mcp"]
startup_timeout_sec = 60
tool_timeout_sec = 600
env_vars = ["YT_MD_PROXY_URL", "YT_MD_WEBSHARE_USER", "YT_MD_WEBSHARE_PASS", "HF_TOKEN"]
```

For **Mistral Vibe** (adapters/configs/mistral-vibe.config.toml), it writes a read-only fragment suitable for dropping directly into ~/.vibe/config.d/vitools.toml so Vibe merges it automatically below ~/.vibe/config.toml without clobbering UI-saved settings:

```
[[mcp_servers]]
name = "yt_md"
transport = "stdio"
command = "uvx"
args = ["--from", "git+https://github.com/Vioxniv/vitools.git@v0.1.0#subdirectory=packages/yt-md", "yt-md-mcp"]
```

For **OpenCode** (adapters/configs/opencode.jsonc), it emits the "type": "local" string-array command format with codemode: false (exposing tools directly on the model's native tool list) and a 600,000 ms timeout:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "yt-md": {
        "type": "local",
        "command": [
          "uvx",
          "--from",
          "git+https://github.com/Vioxniv/vitools.git@v0.1.0#subdirectory=packages/yt-md",
          "yt-md-mcp"
        ],
        "codemode": false,
        "timeout": 600000
      }
    }
  }
}
```

Finally, for **Cursor one-click installation** (adapters/configs/cursor-deeplinks.md), vitools sync Base64-encodes the compact JSON transport payload into Cursor's anysphere.cursor-deeplink URI (cursor://anysphere.cursor-deeplink/mcp/install?name=yt-md&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyItLWZyb20iLCJnaXQraHR0cHM6Ly9naXRodWIuY29tL1Zpb3huaXYvdml0b29scy5naXRAdjAuMS4wI3N1YmRpcmVjdG9yeT1wYWNrYWdlcy95dC1tZCIsInl0LW1kLW1jcCJdfQ==).

### 2.4 Packaging, Versioning, Security, and Hygiene Governance

Every distributable Python package under packages/<tool>/ must obey the **Standalone Package Isolation Rule**: while the root pyproject.toml groups members = ["packages/*"] into a single uv workspace sharing one committed uv.lock for deterministic CI testing, individual tool packages must declare only PyPI-resolvable PEP 621 dependencies and must never reference vitools-core or sibling packages via [tool.uv.sources] (workspace = true). Because Python workspaces do not enforce import isolation automatically, vitools validate statically parses every packages/*/pyproject.toml and verifies standalone wheel builds in an isolated temporary uv environment.
Versioning follows strict Semantic Versioning synchronized across vitool.toml, packages/<tool>/pyproject.toml, and all five generated plugin.json manifests inside plugins/<tool>/. Critically, runtime.git_ref in committed releases must always point to an immutable Git release tag (v0.1.0, or per-tool <tool>-v<semver> tags once multiple tools release on independent schedules) rather than a mutable main branch. Security advisories from December 2026—including the hijacked zotero-mcp-server 0.18.1 release reported by The Hacker News, where malicious code ran upon MCP server startup—demonstrate why pinning immutable Git tags and auditing uv.lock hashes are essential supply-chain controls. On every tagged GitHub Release, .github/workflows/release.yml runs uv export --package vitools-<tool> --format cyclonedx1.5 --frozen -o dist/<tool>.sbom.cdx.json to attach a locked CycloneDX 1.5 Software Bill of Materials alongside SHA-256 digests of all generated plugin bundles.
Trust and credential boundaries are enforced at three layers. First, no secret, API key, or proxy password may ever be committed to vitool.toml or adapters/configs/; credentials resolve strictly from the user's ambient environment or OS keyring at runtime. Second, informed by 2026 MCP security incidents—such as AWS security bulletin 2026-063-AWS (CVE-2026-16584, where an MCP policy control failed open) and Okta's CVE-2026-135413 (where external log text reached models without content boundaries)—any ViTool declaring untrusted_output = true must fail closed on filesystem path validation (rejecting .. traversal and writes into .git/, .claude/, .codex/, .cursor/, .agents/, .vibe/, .opencode/, or ~/.ssh/) and wrap external text inside explicit untrusted-data delimiters. Third, the entire repository ships under the MIT License: yt-dlp and yt-dlp-ejs (both Unlicense, bundling MIT/ISC JavaScript parser helpers) are imported as libraries, while ffmpeg is invoked strictly as an optional user-installed OS binary over subprocess rather than bundling GPLv3+ binaries.

## 3. Meta-Skills: The ViTools Authoring System

To empower contributors and coding agents to add new tools without introducing cross-harness regressions, Vioxniv/vitools ships three meta-authoring skills under skills/ (also packaged together as the skills-only plugins/vitools-meta/ plugin): create-vitool, sync-adapters, and validate-vitool. Each SKILL.md conforms to the strictest cross-harness envelope: --- on line 1, lowercase kebab-case name matching the directory, third-person trigger-rich description ≤1,024 characters, no top-level version key, objective imperative/infinitive body prose (zero second-person pronouns), and total size well under 500 lines and 24,000 bytes.

### 3.1 Meta-Skill Specification: create-vitool

File path: skills/create-vitool/SKILL.md

`````markdown
---
name: create-vitool
description: >-
  This skill should be used when a contributor or agent asks to "create a new vitool", "scaffold a tool in vitools", "add an MCP server to vitools", "build a new plugin for Vioxniv/vitools", or run "vitools new". Scaffolds a canonical packages/<name>/ package, vitool.toml manifest, and companion skills/ directory.
license: MIT
compatibility: Requires Python 3.12+ and uv workspace in Vioxniv/vitools.
metadata:
  author: Vioxniv
  version: "0.1.0"
  category: meta-authoring
---


# Create a New ViTool

## Purpose

Scaffold a new multi-harness tool inside Vioxniv/vitools that compiles cleanly across Claude Code, OpenAI Codex, Cursor, Mistral Vibe, Google Antigravity, OpenCode, and Agent Plugins 1.0.0 without duplicating business logic.

## Architectural Boundaries

1. Place all runtime source code inside packages/<name>/src/<python_pkg>/.
2. Declare zero internal workspace runtime dependencies in packages/<name>/pyproject.toml so uvx --from "git+https://github.com/Vioxniv/vitools.git@<tag>#subdirectory=packages/<name>" builds standalone.
3. Target mcp>=2.2.0,<3.0.0 using from mcp.server import MCPServer and from mcp.server.mcpserver.exceptions import ToolError. Never import the removed mcp.server.fastmcp module.
4. Direct all server logging to stderr. Never write non-JSON-RPC output to stdout.
5. Never hand-edit files under plugins/, .claude-plugin/, .cursor-plugin/, .agents/plugins/, or adapters/configs/; generate them exclusively from vitool.toml.

## Step-by-Step Scaffolding Procedure

1. Inspect existing packages under packages/ and skills under skills/ to confirm no colliding slug exists.
2. Run the deterministic scaffolder from the repository root:

   ```sh
   uv run vitools new <tool-name> --display-name "<Display Name>" --description "<description>" --with-mcp --with-cli
   ```

   Ensure `--display-name` does not start with `Antigravity`, `Gemini`, `Claude`, or `Cursor`, and does not end with `Plugin` or `MCP`.

3. Complete packages/<tool-name>/vitool.toml using references/manifest-contract.md:
   * Configure [runtime] platform markers and optional system binaries.
   * Configure [entrypoints.cli] and [entrypoints.mcp] binaries, startup_timeout_seconds, timeout_seconds, and tool names (1–44 characters).
   * Declare [permissions] outbound domains, filesystem scopes, subprocesses, untrusted_output, and capabilities.
   * Link companion skills under [[skills]].
4. Implement pure domain logic first, then bind thin CLI (cli.py) and MCP (mcp_server.py) entrypoints following references/mcp-v2-rules.md and assets/mcp_server.py.tmpl.
5. Author skills/<tool-name>/SKILL.md:
   * Start --- on line 1 and omit any top-level version key.
   * Write description in third person with concrete user trigger phrases (max 1,024 characters).
   * Write the body in imperative verb-first form (under 300 lines and 15,000 bytes).
   * Reference MCP tools strictly by their bare unprefixed names (for example, yt_transcribe), never client-prefixed forms.
6. Update the workspace lockfile via uv lock and uv sync at the repository root.
7. Run the sync-adapters and validate-vitool procedures to compile harness manifests and verify contract compliance.

## Bundled Resources

* references/manifest-contract.md: Complete field reference for vitool.toml and schemas/vitool.schema.json.
* references/mcp-v2-rules.md: MCP Python SDK v2 MCPServer, ToolAnnotations, Pydantic outputSchema, and ToolError patterns.
* assets/vitool.toml.tmpl: Base manifest template rendered by vitools new.
* assets/mcp_server.py.tmpl: Stdout-safe MCP v2 server skeleton.
* agents/openai.yaml: Codex skill picker display metadata.
`````

### 3.2 Meta-Skill Specification: sync-adapters

File path: `skills/sync-adapters/SKILL.md`

`````markdown
---
name: sync-adapters
description: This skill should be used when a contributor or agent asks to "sync vitools adapters", "regenerate plugin.json or marketplace.json", "update install configs and Cursor deeplinks", "fix adapter drift", or run "vitools sync". Compiles vitool.toml and skills/ into plugins/, root marketplaces, skills.sh.json, and adapters/configs/.
license: MIT
compatibility: Requires Python 3.12+ and uv workspace in Vioxniv/vitools.
metadata:
  author: Vioxniv
  version: "0.1.0"
  category: meta-authoring
---

# Synchronize Multi-Harness Adapters

## Purpose

Deterministically compile every `packages/*/vitool.toml` manifest and canonical `skills/*/` folder into multi-harness plugin bundles, root marketplace catalogs, `skills.sh.json`, and standalone client configurations without manual drift.

## Generated Targets

1. Per-plugin directory `plugins/<tool>/`:
   - `plugin.json` and `mcp.json` targeting Agent Plugins `1.0.0` (omitting `1.1.0`-only top-level keys such as `displayName` so strict `1.0.0` validators pass and Mistral Vibe loads multi-marker folders cleanly).
   - `.claude-plugin/plugin.json` and `.mcp.json` for Claude Code, Codex native plugins, and Cursor.
   - `.codex-plugin/plugin.json` for OpenAI Codex and ChatGPT Workspace GitHub imports.
   - `.cursor-plugin/plugin.json` for Cursor Marketplace imports.
   - `.antigravity-plugin/plugin.json` and `mcp_config.json` (`timeoutSeconds`) for Google Antigravity.
   - `skills/<skill>/` and `assets/` populated via byte-identical file copies (zero symbolic links or junctions).
   - `.generated.sha256` recording SHA-256 hashes of every generated file in the bundle.
2. Root catalogs: `.claude-plugin/marketplace.json`, `.cursor-plugin/marketplace.json`, `.agents/plugins/marketplace.json`, and `skills.sh.json`.
3. Standalone configs under `adapters/configs/`: `claude-code.mcp.json`, `codex.config.toml`, `cursor.mcp.json`, `cursor-deeplinks.md`, `mistral-vibe.config.toml`, `antigravity.mcp_config.json`, and `opencode.jsonc`.

## Synchronization Procedure

1. Confirm all changes were authored inside `packages/<tool>/vitool.toml` or `skills/<skill>/`, never in generated directories.
2. Run the generator from the repository root:

```sh
uv run vitools sync
```

3. Verify zero drift across all generated surfaces:

```sh
uv run vitools validate --check-drift
```

4. Inspect git diff plugins/ adapters/configs/ .claude-plugin/ .cursor-plugin/ .agents/ skills.sh.json against references/adapter-mapping-matrix.md to confirm synchronized versions, git_ref tags, timeouts, and tool names.

## Bundled Resources

* references/adapter-mapping-matrix.md: Field-by-field mapping rules from vitool.toml to all seven target formats and Base64 Cursor deeplinks.
* agents/openai.yaml: Codex skill picker display metadata.
`````

### 3.3 Meta-Skill Specification: validate-vitool

File path: `skills/validate-vitool/SKILL.md`

`````markdown
---
name: validate-vitool
description: This skill should be used when a contributor or agent asks to "validate a vitool", "run vitools contract tests", "smoke test an MCP server", "check plugin manifest hygiene", or "prepare a vitools PR". Runs static schema checks, drift detection, secret/symlink scans, CLI checks, and stdio MCP handshake verification.
license: MIT
compatibility: Requires Python 3.12+, uv, and optional Node.js npx for MCP Inspector CLI checks.
metadata:
  author: Vioxniv
  version: "0.1.0"
  category: meta-authoring
---

# Validate and Smoke-Test a ViTool

## Purpose

Verify that a ViTools package, its companion skills, and its generated multi-harness adapters pass all static schema, isolation, security hygiene, drift, CLI, and live MCP `stdio` wire-protocol checks before commit or release.

## Validation Gates

1. **Manifest & Isolation Gate**: Validates `vitool.toml` against `schemas/vitool.schema.json`, checks SemVer alignment with `pyproject.toml`, and verifies `packages/<tool>/pyproject.toml` declares zero `[tool.uv.sources]` workspace dependencies.
2. **Skill Compliance Gate**: Verifies every `SKILL.md` places `---` on line 1, matches parent directory `name`, omits top-level `version`, keeps `description` ≤1,024 characters in third person, avoids second-person body pronouns, and stays ≤500 lines and ≤24,000 bytes.
3. **Hygiene & Drift Gate**: Confirms zero symbolic links or junctions exist under `plugins/`, scans tracked files for secret patterns, and verifies on-disk artifacts match an in-memory `vitools sync` compilation.
4. **CLI Contract Gate**: Executes `<cli-binary> --help` and `<cli-binary> --version` (expecting exit code `0`) and verifies non-zero exit codes with structured `--json` diagnostics on malformed inputs.
5. **MCP Stdio Wire Gate**: Launches `<mcp-binary>` over `stdio`, performs JSON-RPC `initialize` and `tools/list`, asserts zero stray non-JSON bytes on `stdout`, confirms every tool in `vitool.toml` advertises `ToolAnnotations` and `inputSchema` / `outputSchema` ≤16 KiB, and verifies invalid calls return `isError: true` via `ToolError`.

## Execution Procedure

1. Run static validation, hygiene scanning, and drift detection across the workspace:

```sh
uv run vitools validate --strict --check-drift
```

2. Run offline unit tests and live CLI/MCP wire smoke checks for the target tool:

```sh
uv run pytest packages/<tool>/tests
uv run vitools smoke <tool>
```

3. When Node.js npx is available, run the pinned MCP Inspector CLI smoke test (always pass --tool-args-json rather than --tool-arg to prevent numeric string coercion):

```sh
npx --yes @modelcontextprotocol/inspector@2.11.0 --cli \
  uv run --package vitools-<tool> <mcp-binary> \
  --method tools/list --format json
```

4. When claude or agy CLIs are installed on the workstation, run native client validators:

```sh
claude plugin validate --strict .
claude plugin validate --strict ./plugins/<tool>
agy plugin validate --strict ./plugins/<tool>
```

## Bundled Resources

* references/harness-validation-rules.md: Failure catalog and fixes for strict validation errors across Claude Code, Codex, Cursor, Vibe, Antigravity, and OpenCode.
* agents/openai.yaml: Codex skill picker display metadata.
`````

### 3.4 Supporting Skill Templates and Codex Metadata

Every skill folder includes `agents/openai.yaml` for Codex UI appearance metadata, while `skills/create-vitool/assets/` ships deterministic Jinja-free `string.Template` files rendered by `vitools new`.

Example `skills/create-vitool/agents/openai.yaml`:

```yaml
interface:
  display_name: "Create ViTool"
  short_description: "Scaffold a new multi-harness MCP tool and skill in Vioxniv/vitools"
  default_prompt: "Scaffold a new ViTool package and companion skill following ViTools conventions."
```

Example skills/create-vitool/assets/vitool.toml.tmpl:

```
schema_version = "1.0"

[tool]
name = "${tool_name}"
display_name = "${display_name}"
version = "0.1.0"
short_description = "${short_description}"
description = "${description}"
license = "MIT"
category = "Developer Tools"
keywords = ["vitools", "${tool_name}"]
homepage = "https://github.com/Vioxniv/vitools/tree/main/packages/${tool_name}"
repository = "https://github.com/Vioxniv/vitools"
logo = "assets/logo.png"
antigravity_logo = "assets/logo-antigravity.png"
brand_color = "#1A73E8"
suggested_prompts = [
  "Run ${tool_snake}_doctor to verify ${tool_name} readiness"
]

[author]
name = "Vioxniv"
url = "https://github.com/Vioxniv"

[runtime]
language = "python"
requires_python = ">=3.12"
package_name = "vitools-${tool_name}"
package_dir = "packages/${tool_name}"
launch_strategy = "uvx-git"
git_repo = "https://github.com/Vioxniv/vitools.git"
git_ref = "v0.1.0"

[entrypoints.cli]
binary = "${tool_name}"
module = "${tool_snake}.cli:main"

[entrypoints.mcp]
server_name = "${tool_name}"
binary = "${tool_name}-mcp"
module = "${tool_snake}.mcp_server:main"
transport = "stdio"
startup_timeout_seconds = 60
timeout_seconds = 180
tools = ["${tool_snake}_doctor"]

[permissions]
network_outbound = []
filesystem_read = ["workspace"]
filesystem_write = []
executes_subprocesses = []
secrets_required = []
secrets_optional = []
untrusted_output = false
capabilities = ["Read"]

[[skills]]
name = "${tool_name}"
path = "skills/${tool_name}"
role = "tool-usage"

[adapters]
targets = ["claude-code", "codex", "cursor", "mistral-vibe", "antigravity", "opencode", "agent-plugins"]
```

## 4. Inaugural ViTool: yt-md and the Roblox Research Workflow

> **EDITORIAL NOTE.** The start of Section 4, all of Section 4.1 (the `yt-md` and `roblox-video-miner` skill contracts) and the opening of Section 4.2 were lost when this document was exported. They are not in the source Google Doc either. The build prompt restates the missing requirements in its "Rebuilt Section 4.1" part. Do not guess at any other missing text.

### 4.2 yt-md Package Manifest and Tiered Pipeline (heading restored)

`packages/yt-md/pyproject.toml`:

```toml
[project]
name = "vitools-yt-md"
version = "0.1.0"
description = "Tiered YouTube-to-Markdown transcription and Roblox dev research tool for ViTools."
readme = "README.md"
license = { text = "MIT" }
requires-python = ">=3.12"
dependencies = [
  "mcp>=2.2.0,<3.0.0",
  "pydantic>=2.9.0,<3.0.0",
  "youtube-transcript-api>=1.2.6,<2.0.0",
  "yt-dlp[default]>=2025.11.12",
  "mlx-whisper>=0.4.3; sys_platform == 'darwin' and platform_machine == 'arm64'",
  "faster-whisper>=1.2.1; sys_platform != 'darwin' or platform_machine != 'arm64'",
]

[project.scripts]
yt-md = "yt_md.cli:main"
yt-md-mcp = "yt_md.mcp_server:main"

[build-system]
requires = ["hatchling>=1.25.0"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/yt_md"]
```

The yt_md.pipeline orchestrator executes five deterministic stages on each invocation:

1. **Stage 0 (URL Normalization, Path Containment, and Cache Check)**: urls.py parses standard YouTube URLs (youtube.com/watch?v=, youtu.be/, youtube.com/shorts/, youtube.com/live/) or bare 11-character video IDs (^[A-Za-z0-9_-]{11}$), rejecting non-YouTube domains, playlist URLs lacking a video ID, or leading-hyphen strings (YT_INVALID_URL). Next, pipeline.py resolves output_dir and rejects any path targeting .git, .claude, .codex, .cursor, .agents, .vibe, .opencode, .ssh, or directories outside the active workspace unless --allow-external-output was explicitly set via CLI (YT_OUTPUT_PATH_UNSAFE). If a cached <video_id>-*.md file already exists in output_dir with matching language and schema_version: "1.0" and force_refresh=False, pipeline.py parses its frontmatter and chapter heading line numbers and returns immediately (cache_hit=True).
2. **Stage 1 (Non-Downloading Metadata & JS Runtime Detection)**: media.py queries video metadata (title, uploader/channel, upload_date, duration, chapters) via yt_dlp.YoutubeDL({"skip_download": True, "quiet": True, "no_warnings": True}) and passes the response through ydl.sanitize_info(). Because yt-dlp enables only deno by default among its supported JavaScript runtimes (deno, node, quickjs, bun), media.py probes shutil.which() across ("deno", "node", "qjs", "bun") and explicitly configures js_runtimes for yt-dlp-ejs. If metadata extraction encounters a non-fatal challenge failure while Tier 1 captions succeed, pipeline.py records a warning and falls back to title = f"YouTube Video {video_id}" rather than failing the run.
3. **Stage 2 (Tier 1 Captions-First via** youtube-transcript-api>=1.2.6**)**: captions.py instantiates YouTubeTranscriptApi(proxy_config=...)—attaching WebshareProxyConfig(retries_when_blocked=10) when YT_MD_WEBSHARE_USER and YT_MD_WEBSHARE_PASS are set, or GenericProxyConfig when YT_MD_PROXY_URL is set, while never using browser account cookies (which youtube-transcript-api warns can cause permanent YouTube account bans). Using the modern v1.x instance method ytt_api.list(video_id) (never the removed 0.x get_transcript() classmethod), it checks find_manually_created_transcript(languages) (captions_manual), then find_generated_transcript(languages) (captions_generated), and—if allow_translation=True—translates the first is_translatable track via .translate(languages[0]) (captions_translated), normalizing .fetch().to_raw_data() into Segment(start, end, text) tuples. Exception handling explicitly catches RequestBlocked (and its subclass IpBlocked) *before* their base class CouldNotRetrieveTranscript so IP blocks are never misdiagnosed as missing captions. On TranscriptsDisabled or NoTranscriptFound, Tier 1 either raises YT_CAPTIONS_UNAVAILABLE (when max_tier == "captions") or transitions to Tier 2.
4. **Stage 3 (Tier 2 Ephemeral Audio Extraction)**: Inside tempfile.TemporaryDirectory(prefix="yt_md_"), media.py verifies ffmpeg availability on PATH (YT_MISSING_FFMPEG if missing; while faster-whisper decodes audio via PyAV's bundled libraries, yt-dlp audio extraction and 16 kHz mono WAV normalization still rely on the ffmpeg binary), checks JS runtime availability (YT_MISSING_JS_RUNTIME if format solving fails without a JS engine), and downloads bestaudio/best into an ephemeral 16 kHz mono WAV file guaranteed to be unlinked on context exit.
5. **Stage 4 (Tier 3 Hardware-Matched Local Whisper ASR)**: On macOS arm64, asr.py invokes mlx_whisper.transcribe(str(wav_path), path_or_hf_repo=model_id, language=lang_hint, word_timestamps=False) with default model_id = "mlx-community/whisper-large-v3-turbo", extracting result["segments"]. On Linux, Windows, or x86_64 macOS, asr.py lazy-loads faster_whisper.WhisperModel(model_id, device=device, compute_type="int8") (model_id = "large-v3-turbo"), calls model.transcribe(str(wav_path), language=lang_hint, beam_size=5, vad_filter=True, vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 400}) so Silero VAD strips silence gaps and suppresses repetition hallucinations, and materializes the lazy segments generator into normalized Segment records.

### 4.3 Output Markdown Schema and Token-Safe MCP Server Contract

formatter.py writes every transcript to <output_dir>/<video_id>-<slug>.md with deterministic YAML frontmatter (validated against schemas/yt-md-note.schema.json), an explicit UNTRUSTED_EXTERNAL_TRANSCRIPT HTML boundary comment immediately below the frontmatter, a linked Table of Contents with timestamps, and ~45-second utterance paragraphs grouped under creator chapters (or synthetic 5-minute windows when creator chapters are absent):

````markdown
---
schema_version: "1.0"
video_id: "KnFJl6z5UN0"
source_url: "https://www.youtube.com/watch?v=KnFJl6z5UN0"
title: "Mastering Roblox Input Action System & Cross-Platform UI"
channel: "Roblox Creator Tutorials"
upload_date: "2026-07-15"
duration_seconds: 2418
duration_hms: "00:40:18"
extraction_tier: "captions_manual"
asr_model: null
language: "en"
source_language: "en"
is_translated: false
chapter_count: 3
word_count: 5840
estimated_tokens: 7592
extracted_at_utc: "2026-12-26T23:15:00Z"
content_trust: "untrusted_external"
sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
---


# Mastering Roblox Input Action System & Cross-Platform UI

* **Source**: https://www.youtube.com/watch?v=KnFJl6z5UN0
* **Channel**: Roblox Creator Tutorials | **Duration**: 00:40:18 | **Tier**: captions_manual (en)

## Chapters

1. 00:00:00 — InputContexts and Action Hierarchy
2. 00:20:15 — Scriptable InputBindings vs Deprecated Fire
3. 00:39:43 — Gamepad Selection Caveats

## 00:00:00 — InputContexts and Action Hierarchy

[00:00:00] Welcome back. Now that the Input Action System has reached full release in Roblox Studio, we can replace legacy UserInputService keycode branches with declarative InputContext, InputAction, and InputBinding instances...
````

Over MCP (packages/yt-md/src/yt_md/mcp_server.py), yt-md-mcp uses MCPServer from mcp.server (mcp>=2.2.0), routes all logging to sys.stderr, returns compact Pydantic TranscribeResult payloads containing 1-based heading_line indices so agents read only needed chapters from disk, and raises ToolError (isError: true) on any failure:

```py
import logging
import sys
from typing import Annotated, Literal
from pydantic import BaseModel, Field
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from yt_md.doctor import EnvironmentReport, run_doctor
from yt_md.errors import YtMdError
from yt_md.pipeline import TranscribeOptions, inspect_video_metadata, transcribe_to_markdown

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)

mcp = MCPServer("yt-md")


class ChapterIndexEntry(BaseModel):
    index: int
    title: str
    start_seconds: float
    start_hms: str
    heading_line: int = Field(description="1-based line number in output_path for targeted partial file reads.")


class TranscribeResult(BaseModel):
    video_id: str
    title: str
    channel: str
    output_path: str = Field(description="Absolute path to the generated Markdown note on disk.")
    cache_hit: bool
    extraction_tier: Literal[
        "captions_manual",
        "captions_generated",
        "captions_translated",
        "asr_mlx_whisper",
        "asr_faster_whisper",
    ]
    asr_model: str | None = None
    language: str
    duration_seconds: int
    word_count: int
    estimated_tokens: int
    sha256: str
    chapters: list[ChapterIndexEntry]
    inline_preview: str | None = Field(
        default=None,
        description="Optional bounded preview (max 2,000 chars); full untrusted transcript stays on disk.",
    )
    warnings: list[str] = Field(default_factory=list)


class MetadataResult(BaseModel):
    video_id: str
    title: str
    channel: str
    duration_seconds: int
    manual_caption_languages: list[str]
    generated_caption_languages: list[str]
    chapter_count: int
    chapters: list[str]


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    )
)
def yt_transcribe(
    url_or_id: Annotated[str, Field(min_length=11, max_length=2048, description="YouTube video URL or 11-char ID.")],
    output_dir: Annotated[str, Field(description="Workspace-relative or permitted directory for the .md file.")] = "./notes/transcripts",
    languages: Annotated[list[str], Field(description="Preferred BCP-47 language codes in priority order.")] = ["en", "en-US", "en-GB"],
    max_tier: Annotated[Literal["captions", "asr"], Field(description="Stop after captions or allow local Whisper ASR fallback.")] = "asr",
    allow_translation: Annotated[bool, Field(description="Allow YouTube caption translation if preferred language is absent.")] = False,
    whisper_model: Annotated[str | None, Field(description="Optional override for MLX or Faster-Whisper model ID.")] = None,
    force_refresh: Annotated[bool, Field(description="Re-extract and overwrite cached Markdown note.")] = False,
    inline_preview_chars: Annotated[int, Field(ge=0, le=2000, description="Optional bounded preview characters (0 keeps transcript strictly on disk).")] = 0,
) -> TranscribeResult:
    """Transcribe a YouTube video to a chapter-aligned Markdown file on disk and return compact metadata plus chapter line numbers."""
    try:
        opts = TranscribeOptions(
            url_or_id=url_or_id,
            output_dir=output_dir,
            languages=languages,
            max_tier=max_tier,
            allow_translation=allow_translation,
            whisper_model=whisper_model,
            force_refresh=force_refresh,
            inline_preview_chars=inline_preview_chars,
        )
        return transcribe_to_markdown(opts)
    except YtMdError as exc:
        raise ToolError(f"[{exc.code}] {exc.message} Remediation: {exc.remediation}") from exc


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    )
)
def yt_metadata(
    url_or_id: Annotated[str, Field(min_length=11, max_length=2048, description="YouTube video URL or 11-char ID.")],
) -> MetadataResult:
    """Inspect YouTube video title, duration, chapters, and available caption tracks without downloading audio."""
    try:
        return inspect_video_metadata(url_or_id)
    except YtMdError as exc:
        raise ToolError(f"[{exc.code}] {exc.message} Remediation: {exc.remediation}") from exc


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )
)
def yt_doctor() -> EnvironmentReport:
    """Check local platform architecture, MLX/Faster-Whisper availability, ffmpeg binary, and JS runtimes for yt-dlp-ejs."""
    return run_doctor()


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
```

### 4.4 Error Taxonomy and Offline Mockable Test Plan

Every domain failure raises a typed YtMdError(code, message, remediation, exit_code) that maps deterministically to CLI exit codes and MCP ToolError exceptions:

| Error Code | Trigger Condition | CLI Exit Code | MCP Wire Result | Remediation Guidance |
| :---- | :---- | :---- | :---- | :---- |
| YT_INVALID_URL | Malformed URL, non-YouTube host, playlist-only URL, or invalid 11-char ID | 2 | ToolError (isError: true) | Pass a valid YouTube watch, short, live, youtu.be URL, or 11-character video ID. |
| YT_OUTPUT_PATH_UNSAFE | output_dir targets .git/agent config directories or escapes workspace without CLI override | 2 | ToolError (isError: true) | Write inside a safe workspace directory such as ./notes/transcripts 94 . |
| YT_VIDEO_UNAVAILABLE | Video is private, deleted, members-only, or geo-blocked | 3 | ToolError (isError: true) | Confirm the video is public and reachable in the current region 106 . |
| YT_CAPTIONS_UNAVAILABLE | TranscriptsDisabled or NoTranscriptFound when max_tier="captions" | 4 | ToolError (isError: true) | Retry with max_tier="asr" (--max-tier asr) or set allow_translation=True 106 . |
| YT_IP_BLOCKED | YouTube returns HTTP 429 / reCAPTCHA (IpBlocked) or bot login check (RequestBlocked) and ASR fallback cannot proceed | 5 | ToolError (isError: true) | Set rotating residential proxy env vars (YT_MD_WEBSHARE_USER/PASS or YT_MD_PROXY_URL); avoid account cookies 101 . |
| YT_MISSING_FFMPEG | Tier 2 audio extraction reached without ffmpeg / ffprobe on PATH | 6 | ToolError (isError: true) | Install ffmpeg (brew install ffmpeg, apt install ffmpeg, or winget install Gyan.FFmpeg) 96 . |
| YT_MISSING_JS_RUNTIME | Tier 2 yt-dlp-ejs challenge fails with none of deno, node, qjs, or bun available | 6 | ToolError (isError: true) | Install deno (recommended) or node on PATH 96 . |
| YT_ASR_FAILED | Tier 3 Whisper inference or Hugging Face model load fails | 7 | ToolError (isError: true) | Run yt_doctor / yt-md doctor to check disk space, HF_TOKEN/network reachability, and Whisper installation. |

Because GitHub Actions runners operate from cloud-provider IP ranges routinely blocked by YouTube (RequestBlocked / IpBlocked) and should not download 1.5 GB Whisper checkpoints on every commit, yt_md.pipeline injects three typing.Protocol seams (CaptionProvider, MediaExtractor, and WhisperBackend). The test suite under packages/yt-md/tests/ executes entirely offline against deterministic JSON and 1-second sine-wave WAV fixtures, verifying: (1) URL normalization and flag-injection rejection (test_urls.py); (2) Tier 1 manual -> generated -> translated resolution, TranscriptsDisabled fallback into Tier 2/3, guaranteed temporary WAV directory cleanup on ASR exceptions, and IpBlocked prioritization ahead of CouldNotRetrieveTranscript (test_pipeline_tiers.py); (3) path-traversal blocking into .claude/ or ../, YAML frontmatter schema validity, accurate 1-based heading_line indices, and untrusted prompt-injection banner wrapping (test_formatter_security.py); and (4) live stdio subprocess JSON-RPC initialize, tools/list, yt_doctor, and ToolError flag assertions with zero stray stdout bytes (test_mcp_contract.py).

## 5. Agent-Ready Implementation Handoff (Phased Build Plan)

The repository build plan is structured into five concrete Work Orders across Phases 0–3. Once **WO-0** merges, **WO-1**, **WO-2A**, and **WO-3A** operate on disjoint directory subtrees and can be assigned to three coding agents **in parallel**, converging in **WO-3B** for full monorepo compilation and end-to-end verification.

| Work Order | Phase | Deliverables Summary | Prerequisites | Parallelizable With |
| :---- | :---- | :---- | :---- | :---- |
| **WO-0** | Phase 0 | Repo skeleton, uv workspace, vitool.schema.json, vitools-core validator, 3-OS CI & SBOM release workflows | None | — |
| **WO-1** | Phase 1 | vitools sync multi-harness compiler, root marketplace catalogs, standalone configs/deeplinks, docs/install.md | WO-0 | WO-2A, WO-3A |
| **WO-2A** | Phase 2 | Meta-skills (create-vitool, sync-adapters, validate-vitool), vitools new scaffolder & vitools smoke | WO-0 | WO-1, WO-3A |
| **WO-3A** | Phase 3 | yt-md tiered pipeline, CLI, MCP v2 server, offline protocol tests, yt-md & roblox-video-miner skills | WO-0 | WO-1, WO-2A |
| **WO-3B** | Phase 3 | Full vitools sync generation (plugins/yt-md, plugins/vitools-meta), MCP Inspector & drift gates | WO-1, WO-2A, WO-3A | — |

### 5.1 Work Order 0 (Phase 0): Repo Skeleton, Manifest Schema, and CI Gates

**Target File Paths**: LICENSE, .gitignore, .python-version, README.md, AGENTS.md, CLAUDE.md, docs/security.md, pyproject.toml, schemas/vitool.schema.json, schemas/yt-md-note.schema.json, scripts/ci_verify.py, packages/vitools-core/pyproject.toml, packages/vitools-core/src/vitools_core/{__init__.py,cli.py,manifest.py,validator.py}, packages/vitools-core/tests/test_manifest_schema.py, .github/workflows/{ci.yml,release.yml}.
**Acceptance Criteria**:

1. uv lock and uv sync succeed on Python 3.12+, establishing [tool.uv.workspace] members = ["packages/*"] and a committed uv.lock.
2. schemas/vitool.schema.json enforces Draft 2020-12 validation, rejecting invalid kebab-case tool slugs, non-MIT licenses, tool names exceeding 44 characters, and Antigravity-disallowed display_name prefixes/suffixes (Antigravity*, Gemini*, Claude*, Cursor*, *Plugin, *MCP).
3. vitools validate --strict enforces standalone package isolation (rejecting [tool.uv.sources] runtime workspace dependencies in distributable packages), SKILL.md compliance (--- on line 1, folder-matching name, no top-level version, third-person description ≤1,024 chars, body ≤500 lines and ≤24,000 bytes), zero symbolic links under plugins/, and credential regex scanning.
4. .github/workflows/ci.yml executes ruff check, ruff format --check, pytest, and vitools validate --strict --check-drift across macos-14, ubuntu-latest, and windows-latest; .github/workflows/release.yml exports CycloneDX 1.5 SBOMs (uv export --format cyclonedx1.5 --frozen) and SHA-256 checksums.

**Verification Commands**:

```sh
uv lock && uv sync
uv run ruff check .
uv run pytest packages/vitools-core/tests
uv run vitools validate --strict
```

**Copy-Pasteable Coding Agent Prompt**:
Implement Phase 0 (WO-0) of docs/vitools-rfc.md in the repository root.

1. Create the MIT LICENSE, .python-version (3.12), .gitignore, AGENTS.md, CLAUDE.md, docs/security.md, scripts/ci_verify.py, and root pyproject.toml configured as an Astral uv workspace ([tool.uv.workspace] members = ["packages/*"]) with ruff, pytest, and mypy in [dependency-groups] dev.
2. Write schemas/vitool.schema.json and schemas/yt-md-note.schema.json matching Sections 2.2 and 4.3 of docs/vitools-rfc.md.
3. Scaffold packages/vitools-core (pyproject.toml with hatchling, Python >=3.12, dependencies: pydantic>=2.9, jsonschema>=4.23, pyyaml>=6.0) exposing the vitools CLI (vitools_core.cli:main).
4. Implement manifest.py (parsing vitool.toml with tomllib and validating against schemas/vitool.schema.json) and validator.py enforcing: standalone pyproject dependencies (no workspace = true in non-vitools-core packages), SKILL.md compliance (--- on line 1, matching folder name, no top-level version key, third-person description <=1024 chars, body <=500 lines and <=24000 bytes), zero symlinks under plugins/, and secret-pattern hygiene checks.
5. Create .github/workflows/ci.yml (macos-14, ubuntu-latest, windows-latest) and .github/workflows/release.yml (CycloneDX 1.5 SBOM export + SHA-256 digests).
6. Write unit tests in packages/vitools-core/tests/test_manifest_schema.py covering valid and invalid manifests and SKILL.md fixtures, then run uv sync, uv run ruff check ., and uv run pytest.

### 5.2 Work Order 1 (Phase 1): Multi-Harness Adapter Compiler and Install Docs

**Target File Paths**: packages/vitools-core/src/vitools_core/generator.py, packages/vitools-core/tests/test_generator.py, docs/install.md, README.md.
**Acceptance Criteria**:

1. uv run vitools sync reads every packages/*/vitool.toml (plus the skills-only vitools-meta bundle definition) and deterministically generates plugins/<tool>/ containing Agent Plugins 1.0.0 plugin.json (without 1.1.0-only top-level displayName) and mcp.json ("type": "stdio"), .claude-plugin/plugin.json, .codex-plugin/plugin.json, .cursor-plugin/plugin.json, .mcp.json, .antigravity-plugin/plugin.json, mcp_config.json (timeoutSeconds), vendored file copies (zero symlinks) of skills/ and assets/, and .generated.sha256.
2. uv run vitools sync generates .claude-plugin/marketplace.json, .cursor-plugin/marketplace.json, .agents/plugins/marketplace.json, skills.sh.json, and all seven files under adapters/configs/ (claude-code.mcp.json, codex.config.toml, cursor.mcp.json, cursor-deeplinks.md, mistral-vibe.config.toml, antigravity.mcp_config.json, opencode.jsonc).
3. uv run vitools validate --check-drift recomputes all outputs in memory and fails with a file-level diff summary if any generated artifact on disk was manually edited or is out of date.
4. docs/install.md documents exact install, update, timeout, and verification steps across all six harnesses plus npx skills, explicitly covering Cursor Free/Pro (~/.cursor/plugins/local/ and cursor:// deeplinks) vs. Cursor Teams/Enterprise marketplace imports and OpenCode timeout configuration.

**Verification Commands**:

```sh
uv run pytest packages/vitools-core/tests/test_generator.py
uv run vitools sync
uv run vitools validate --strict --check-drift
```

**Copy-Pasteable Coding Agent Prompt**:
Implement Phase 1 (WO-1) of docs/vitools-rfc.md to build the deterministic multi-harness adapter compiler.

1. Implement packages/vitools-core/src/vitools_core/generator.py and wire vitools sync and vitools configs (including --local dev overrides) into vitools_core/cli.py, plus --check-drift into validator.py.
2. Emit deterministic JSON (2-space indent, trailing newline) and TOML artifacts matching Section 2.3 of docs/vitools-rfc.md:
   * plugins/<tool>/plugin.json and mcp.json strictly conforming to Agent Plugins 1.0.0 closed schemas (no top-level displayName in 1.0.0 plugin.json; "type": "stdio" in mcp.json).
   * plugins/<tool>/.claude-plugin/plugin.json, .codex-plugin/plugin.json, .cursor-plugin/plugin.json, .mcp.json.
   * plugins/<tool>/.antigravity-plugin/plugin.json and mcp_config.json (timeoutSeconds).
   * Clean file copies (zero symlinks) of declared skills and logo assets into plugins/<tool>/, recorded in .generated.sha256.
   * Root .claude-plugin/marketplace.json, .cursor-plugin/marketplace.json, .agents/plugins/marketplace.json, and skills.sh.json.
   * Standalone configs in adapters/configs/: claude-code.mcp.json, codex.config.toml, cursor.mcp.json, cursor-deeplinks.md (cursor://anysphere.cursor-deeplink/mcp/install?name=...&config=...), mistral-vibe.config.toml, antigravity.mcp_config.json, and opencode.jsonc (command array, codemode: false, millisecond timeout).
3. Add unit tests in packages/vitools-core/tests/test_generator.py verifying JSON/TOML parsing, Base64 Cursor deeplink round-tripping, and drift detection.
4. Write docs/install.md and update README.md with per-harness installation and verification commands.

### 5.3 Work Order 2A (Phase 2): Meta-Authoring Skills, Scaffolder, and Wire Smoke Tester

**Target File Paths**: packages/vitools-core/src/vitools_core/{scaffold.py,smoke.py}, packages/vitools-core/tests/{test_scaffold.py,test_smoke.py}, skills/create-vitool/**, skills/sync-adapters/**, skills/validate-vitool/**.
**Acceptance Criteria**:

1. uv run vitools new <sample> scaffolds packages/<sample>/ (vitool.toml, standalone pyproject.toml targeting mcp>=2.2.0, cli.py, mcp_server.py, square PNG icons including 10%-padded logo-antigravity.png, and tests/) plus skills/<sample>/SKILL.md, passing vitools validate --strict immediately in an isolated test workspace.
2. uv run vitools smoke <tool> runs <cli-binary> --help and --version (asserting exit 0) and executes a real subprocess stdio JSON-RPC 2.0 MCP handshake (initialize -> notifications/initialized -> tools/list), failing if any non-JSON bytes appear on stdout, if any tool declared in vitool.toml is missing, if ToolAnnotations are absent, or if inputSchema / outputSchema exceeds 16 KiB.
3. All files under skills/create-vitool/, skills/sync-adapters/, and skills/validate-vitool/ (SKILL.md, references/*.md, assets/*.tmpl, agents/openai.yaml) pass vitools validate --strict.

**Verification Commands**:

```sh
uv run pytest packages/vitools-core/tests/test_scaffold.py packages/vitools-core/tests/test_smoke.py
uv run vitools validate --strict
```

**Copy-Pasteable Coding Agent Prompt**:
Implement Phase 2 (WO-2A) of docs/vitools-rfc.md to deliver the ViTools meta-authoring skills, scaffolder, and MCP wire smoke tester.

1. Implement packages/vitools-core/src/vitools_core/scaffold.py (vitools new <name>) rendering a standalone Python package (vitool.toml, pyproject.toml with mcp>=2.2.0,<3.0.0, cli.py, mcp_server.py using MCPServer and ToolError, 512x512 PNG logos, and tests/) plus skills/<name>/SKILL.md.
2. Implement packages/vitools-core/src/vitools_core/smoke.py (vitools smoke <name>) checking <cli-binary> --help/--version and executing a subprocess stdio JSON-RPC 2.0 handshake (initialize -> notifications/initialized -> tools/list), asserting stdout purity, tool list parity with vitool.toml, ToolAnnotations presence, and 16 KiB schema bounds.
3. Write the complete skills/create-vitool/, skills/sync-adapters/, and skills/validate-vitool/ directories matching Section 3 of docs/vitools-rfc.md, including references/*.md, assets/*.tmpl, and agents/openai.yaml. Ensure strictly imperative body prose, third-person descriptions, and zero top-level version keys in SKILL.md.
4. Add unit/integration tests in test_scaffold.py and test_smoke.py (including a negative test confirming stray print() calls on stdout fail the MCP smoke gate), then run uv run pytest.

### 5.4 Work Order 3A (Phase 3): yt-md Core Pipeline, MCP Server, CLI, and Companion Skills

**Target File Paths**: packages/yt-md/{vitool.toml,pyproject.toml,README.md,assets/logo.png,assets/logo-antigravity.png}, packages/yt-md/src/yt_md/{__init__.py,models.py,errors.py,urls.py,captions.py,media.py,asr.py,formatter.py,pipeline.py,doctor.py,cli.py,mcp_server.py}, packages/yt-md/tests/{fixtures/*,test_urls.py,test_pipeline_tiers.py,test_formatter_security.py,test_mcp_contract.py}, skills/yt-md/**, skills/roblox-video-miner/**.
**Acceptance Criteria**:

1. packages/yt-md/pyproject.toml locks cleanly across all platforms in uv.lock using PEP 508 markers (mlx-whisper>=0.4.3 on darwin + arm64; faster-whisper>=1.2.1 elsewhere; yt-dlp[default]>=2025.11.12; youtube-transcript-api>=1.2.6; mcp>=2.2.0) with zero internal workspace dependencies.
2. yt_md implements Stage 0 URL parsing + workspace path containment + SHA-256 disk caching, Tier 1 YouTubeTranscriptApi(proxy_config=...).list(video_id) (manual -> generated -> optional translated, catching RequestBlocked/IpBlocked explicitly ahead of CouldNotRetrieveTranscript), Tier 2 ephemeral TemporaryDirectory WAV extraction via yt_dlp.YoutubeDL with sanitize_info() and auto-detected JS runtimes (deno, node, qjs, bun) + ffmpeg, and Tier 3 mlx_whisper / faster_whisper (compute_type="int8", vad_filter=True).
3. Output Markdown files validate against schemas/yt-md-note.schema.json, include the UNTRUSTED_EXTERNAL_TRANSCRIPT HTML boundary comment, group ~45-second paragraphs under chapters (or 5-minute fallback headings), and return compact TranscribeResult payloads with 1-based heading_line indices over MCP.
4. yt-md CLI (transcribe, metadata, doctor with --json and exit codes 0, 2–7) and yt-md-mcp (yt_transcribe, yt_metadata, yt_doctor on MCPServer raising ToolError) pass 100% offline mocked tests.
5. skills/yt-md/ and skills/roblox-video-miner/ (including references/luau-2026-modernization.md and assets/roblox-research-note.md.tmpl) pass vitools validate --strict.

**Verification Commands**:

```sh
uv lock && uv sync
uv run ruff check packages/yt-md
uv run pytest packages/yt-md/tests
uv run --package vitools-yt-md yt-md doctor --json
```

**Copy-Pasteable Coding Agent Prompt**:
Implement Phase 3A (WO-3A) of docs/vitools-rfc.md to build the yt-md runtime package and its yt-md and roblox-video-miner skills.

1. Create packages/yt-md/vitool.toml, standalone packages/yt-md/pyproject.toml (with PEP 508 markers for mlx-whisper vs faster-whisper and yt-dlp[default]>=2025.11.12), and 512x512 PNG logos in packages/yt-md/assets/ matching Sections 2.2 and 4.2 of docs/vitools-rfc.md.
2. Implement packages/yt-md/src/yt_md/:
   * urls.py & errors.py: Strict 11-char YouTube ID extraction and YtMdError codes/exit mappings (2 through 7) matching Section 4.4.
   * captions.py: Tier 1 via YouTubeTranscriptApi(proxy_config=...).list(video_id) (manual -> generated -> optional translated), catching RequestBlocked/IpBlocked distinctly before CouldNotRetrieveTranscript.
   * media.py: Non-downloading metadata + chapters via yt_dlp.YoutubeDL + sanitize_info(), explicit JS runtime probing (deno, node, qjs, bun) for yt-dlp-ejs, and TemporaryDirectory 16 kHz mono WAV extraction via ffmpeg.
   * asr.py: Tier 3 dispatch to mlx_whisper.transcribe (mlx-community/whisper-large-v3-turbo) on darwin+arm64 and lazy-cached faster_whisper.WhisperModel (large-v3-turbo, compute_type="int8", vad_filter=True) elsewhere.
   * formatter.py & pipeline.py: Fail-closed output path containment, YAML frontmatter matching schemas/yt-md-note.schema.json, UNTRUSTED_EXTERNAL_TRANSCRIPT HTML comment banner, chapter alignment, and 1-based heading_line indices.
   * doctor.py, cli.py, and mcp_server.py: yt-md CLI (transcribe, metadata, doctor, --json) and yt-md-mcp (MCPServer from mcp.server, ToolAnnotations, ToolError, all logs to stderr).
3. Author skills/yt-md/ and skills/roblox-video-miner/ matching Section 4.1 (covering Luau New Type Solver --!strict + Workspace.UseNewLuauTypeSolver, Luau 0.749 idioms, Input Action System, server-side RemoteEvent validation, and built-in Roblox Studio MCP cross-verification).
4. Write offline unit and stdio MCP contract tests under packages/yt-md/tests/ using Protocol fakes and JSON fixtures, then run uv sync, uv run ruff check packages/yt-md, and uv run pytest packages/yt-md/tests.

### 5.5 Work Order 3B (Phase 3 Integration): End-to-End Sync and Inspector Verification

**Target File Paths**: plugins/yt-md/**, plugins/vitools-meta/**, .claude-plugin/marketplace.json, .cursor-plugin/marketplace.json, .agents/plugins/marketplace.json, skills.sh.json, adapters/configs/**.
**Acceptance Criteria**:

1. uv run vitools sync compiles plugins/yt-md/, plugins/vitools-meta/, all three root marketplace.json catalogs, skills.sh.json, and adapters/configs/* without errors or warnings.
2. uv run vitools validate --strict --check-drift and uv run vitools smoke yt-md both exit 0.
3. Pinned MCP Inspector CLI (@modelcontextprotocol/inspector@2.11.0) succeeds on tools/call for yt_doctor (exit code 0, valid structuredContent) and returns exit code 5 (isError: true) when yt_transcribe receives a non-YouTube URL.
6. uv export --package vitools-yt-md --format cyclonedx1.5 --frozen produces a valid CycloneDX 1.5 JSON SBOM with a clean git status tree ready for v0.1.0 tagging.

**Verification Commands**:

```sh
uv run vitools sync
uv run vitools validate --strict --check-drift
uv run vitools smoke yt-md
uv run pytest
npx --yes @modelcontextprotocol/inspector@2.11.0 --cli \
  uv run --package vitools-yt-md yt-md-mcp \
  --method tools/call --tool-name yt_doctor \
  --tool-args-json '{}' --format json
```

**Copy-Pasteable Coding Agent Prompt**:
Execute Phase 3B (WO-3B) of docs/vitools-rfc.md to integrate, compile, and verify the complete Vioxniv/vitools monorepo.

1. Run uv run vitools sync to generate plugins/yt-md/, plugins/vitools-meta/, .claude-plugin/marketplace.json, .cursor-plugin/marketplace.json, .agents/plugins/marketplace.json, skills.sh.json, and all files under adapters/configs/.
2. Run uv run vitools validate --strict --check-drift and fix any schema, frontmatter, symlink, hygiene, or drift issues.
3. Run uv run vitools smoke yt-md and uv run pytest across the entire workspace.
4. Run the pinned MCP Inspector CLI (npx --yes @modelcontextprotocol/inspector@2.11.0 --cli uv run --package vitools-yt-md yt-md-mcp ...) with --tool-args-json to verify tools/list, a yt_doctor call (exit code 0 with valid structuredContent), and an expected ToolError failure on yt_transcribe with {"url_or_id": "https://example.com/not-youtube"} (exit code 5 / isError: true).
5. Verify uv export --package vitools-yt-md --format cyclonedx1.5 --frozen succeeds cleanly and confirm git status leaves a clean, reproducible tree ready for v0.1.0 release tagging.

## Works cited

1. Marketplace reference - Claude Code Docs, [https://code.claude.com/docs/en/plugins/marketplace-reference](https://code.claude.com/docs/en/plugins/marketplace-reference)
2. Build skills | ChatGPT Learn, [https://learn.chatgpt.com/docs/build-skills](https://learn.chatgpt.com/docs/build-skills)
3. Plugins | SpaceXSI Docs - Grok API documentation, [https://cursor.com/docs/plugins](https://cursor.com/docs/plugins)
4. Plugins | Mistral documentation, [https://docs.mistral.ai/vibe/code/cli/plugins](https://docs.mistral.ai/vibe/code/cli/plugins)
5. Build plugins | Google Antigravity Docs, [https://antigravity.google/docs/build-plugins/](https://antigravity.google/docs/build-plugins/)
6. Specification - Agent Skills, [https://agentskills.io/specification](https://agentskills.io/specification)
7. One repo, fewer duplicates: building a shared AI agent marketplace, [https://arinco.com.au/blog/one-repo-fewer-duplicates-building-a-shared-ai-agent-marketplace/](https://arinco.com.au/blog/one-repo-fewer-duplicates-building-a-shared-ai-agent-marketplace/)
8. Using workspaces | uv - Astral Docs, [https://docs.astral.sh/uv/concepts/projects/workspaces/](https://docs.astral.sh/uv/concepts/projects/workspaces/)
9. Agent Plugins Explained: Skills and MCP in One Folder - Medium, [https://techwithibrahim.medium.com/agent-plugins-explained-skills-and-mcp-in-one-folder-9f6e49b517d7](https://techwithibrahim.medium.com/agent-plugins-explained-skills-and-mcp-in-one-folder-9f6e49b517d7)
10. skills/AGENTS.md at main · expo/skills - GitHub, [https://github.com/expo/skills/blob/main/AGENTS.md](https://github.com/expo/skills/blob/main/AGENTS.md)
11. Model Context Protocol - ChatGPT Learn, [https://learn.chatgpt.com/docs/extend/mcp](https://learn.chatgpt.com/docs/extend/mcp)
12. How to Add an MCP Server to Codex in config.toml (2026), [https://www.memorylake.ai/en/blogs/codex-mcp-config](https://www.memorylake.ai/en/blogs/codex-mcp-config)
13. Plugins reference | SpaceXSI Docs - Grok API documentation, [https://docs.grok.com/build/agents-window/reference/plugins](https://docs.grok.com/build/agents-window/reference/plugins)
14. Manage plugins for AI coding agents | Devolutions UniGetUI, [https://docs.devolutions.net/unigetui/guides/extensions/agent-plugins](https://docs.devolutions.net/unigetui/guides/extensions/agent-plugins)
15. What is the Agent Plugins Specification? Codex, Cursor and more, [https://flaviocopes.com/ai-glossary/agent-plugins/](https://flaviocopes.com/ai-glossary/agent-plugins/)
16. mozarkai/optics-agent-plugins: Claude Code plugin ... - GitHub, [https://github.com/mozarkai/optics-agent-plugins](https://github.com/mozarkai/optics-agent-plugins)
17. Installation - Streamlink 8.6.3 documentation, [https://streamlink.github.io/install.html](https://streamlink.github.io/install.html)
18. github.com/TanukiMa/spn-ng/go v0.0.0-20261007030005, [https://libraries.io/go/github.com%2FTanukiMa%2Fspn-ng%2Fgo](https://libraries.io/go/github.com%2FTanukiMa%2Fspn-ng%2Fgo)
19. MCP servers - OpenCode, [https://opencode.ai/docs/mcp-servers/](https://opencode.ai/docs/mcp-servers/)
20. 9 Timeouts in Claude Code, Codex and Gemini CLI That Cut Long, [https://dev.to/gabrielanhaia/9-timeouts-in-claude-code-codex-and-gemini-cli-that-cut-long-test-runs-short-17eb](https://dev.to/gabrielanhaia/9-timeouts-in-claude-code-codex-and-gemini-cli-that-cut-long-test-runs-short-17eb)
21. Add and Configure MCP Servers in Codex - Valv, [https://valv.sh/resources/codex-mcp/](https://valv.sh/resources/codex-mcp/)
22. Adding Custom Tools to a Python MCP Server with FastMCP, [https://agentcat.com/guides/adding-custom-tools-mcp-server-python/](https://agentcat.com/guides/adding-custom-tools-mcp-server-python/)
23. How to Build an MCP Server: Python and TypeScript | TrainMyAgent, [https://www.trainmyagent.com/resources/build-mcp-server-guide](https://www.trainmyagent.com/resources/build-mcp-server-guide)
24. MCP Security Best Practices for AI Agents (2026) | YSecurity, [https://ysecurity.io/blog/mcp-security-best-practices/](https://ysecurity.io/blog/mcp-security-best-practices/)
25. Agent Plugins 1.0: Portable Package Format for AI Skills, [https://aaif.io/blog/from-skills-and-tools-to-portable-agent-plugins](https://aaif.io/blog/from-skills-and-tools-to-portable-agent-plugins)
26. How to Add Skills to Claude Code and Codex (2026) - Mote, [https://www.getmote.md/guides/claude-code-skills](https://www.getmote.md/guides/claude-code-skills)
27. [https://github.com/anthropics/claude-plugins-official/blob/main/plugins/plugin-dev/skills/skill-development/SKILL.md](https://github.com/anthropics/claude-plugins-official/blob/main/plugins/plugin-dev/skills/skill-development/SKILL.md)
28. Best practices for skill creators - Agent Skills, [https://agentskills.io/skill-creation/best-practices](https://agentskills.io/skill-creation/best-practices)
29. Managing AI Agent Skills with \`npx skills\`: A Practical Guide, [https://dev.to/toyama0919/managing-ai-agent-skills-with-npx-skills-a-practical-guide-2an8](https://dev.to/toyama0919/managing-ai-agent-skills-with-npx-skills-a-practical-guide-2an8)
30. skills.sh Explained: The Open Agent Skills Directory, npx skills add, [https://qaskills.sh/blog/skills-sh-agent-skills-directory-guide](https://qaskills.sh/blog/skills-sh-agent-skills-directory-guide)
31. skills/skills.sh.json at main · scenario-labs/skills - GitHub, [https://github.com/scenario-labs/skills/blob/main/skills.sh.json](https://github.com/scenario-labs/skills/blob/main/skills.sh.json)
32. Agent Plugins Specification, [https://agent-plugins.org/specification](https://agent-plugins.org/specification)
33. Agent plugin authoring reference - Visual Studio Code, [https://code.visualstudio.com/docs/agents/reference/agent-plugin-reference](https://code.visualstudio.com/docs/agents/reference/agent-plugin-reference)
34. agent-plugins-spec/spec/1.0.0.md at main - GitHub, [https://github.com/agentplugins/agent-plugins-spec/blob/main/spec/1.0.0.md](https://github.com/agentplugins/agent-plugins-spec/blob/main/spec/1.0.0.md)
35. MCP runtime - Agent Plugins, [https://agent-plugins.org/client-implementers/mcp-runtime](https://agent-plugins.org/client-implementers/mcp-runtime)
36. Google Antigravity MCP & Skills Setup Guide: mcp_config.json, agy, [https://mcp.so/blog/google-antigravity-mcp-skills-setup](https://mcp.so/blog/google-antigravity-mcp-skills-setup)
37. MCP release notes - Speakeasy, [https://www.speakeasy.com/mcp/release-notes](https://www.speakeasy.com/mcp/release-notes)
38. Create a marketplace - Claude Code Docs, [https://code.claude.com/docs/en/plugins/create-marketplace](https://code.claude.com/docs/en/plugins/create-marketplace)
39. Importing and syncing plugin marketplaces from GitHub, [https://help.openai.com/en/articles/20001504-importing-and-syncing-plugin-marketplaces-from-github](https://help.openai.com/en/articles/20001504-importing-and-syncing-plugin-marketplaces-from-github)
40. skills/.cursor-plugin/marketplace.json at main · zoom/skills · GitHub, [https://github.com/zoom/skills/blob/main/.cursor-plugin/marketplace.json](https://github.com/zoom/skills/blob/main/.cursor-plugin/marketplace.json)
41. Plugins | Google Antigravity Docs, [https://antigravity.google/docs/plugins/](https://antigravity.google/docs/plugins/)
42. How to Build Your Own Google Antigravity Plugin: Packaging Skills, [https://dev.to/gde/how-to-build-your-own-google-antigravity-plugin-packaging-skills-mcp-servers-subagents-rules-23p9](https://dev.to/gde/how-to-build-your-own-google-antigravity-plugin-packaging-skills-mcp-servers-subagents-rules-23p9)
43. Plugins - OpenCode, [https://opencode.ai/docs/plugins/](https://opencode.ai/docs/plugins/)
44. Claude Code Plugins and Marketplaces | Compendium, [https://jasoncolapietro.com/compendium/chapters/ch16/](https://jasoncolapietro.com/compendium/chapters/ch16/)
45. Import and sync plugins from GitHub - ChatGPT Learn, [https://developers.openai.com/codex/enterprise/plugin-management](https://developers.openai.com/codex/enterprise/plugin-management)
46. [https://www.codex-marketplace.com/docs](https://www.codex-marketplace.com/docs)
47. mistral-vibe/vibe/plugins/builtins/vibe/skills/vibe/SKILL.md at main, [https://github.com/mistralai/mistral-vibe/blob/main/vibe/plugins/builtins/vibe/skills/vibe/SKILL.md](https://github.com/mistralai/mistral-vibe/blob/main/vibe/plugins/builtins/vibe/skills/vibe/SKILL.md)
48. plugin.json - atlassian-mcp-server - GitHub, [https://github.com/atlassian/atlassian-mcp-server/blob/main/.cursor-plugin/plugin.json](https://github.com/atlassian/atlassian-mcp-server/blob/main/.cursor-plugin/plugin.json)
49. MCP | Google Antigravity Docs, [https://antigravity.google/docs/mcp/](https://antigravity.google/docs/mcp/)
50. Config basics - ChatGPT Learn, [https://learn.chatgpt.com/docs/config-file/config-basic](https://learn.chatgpt.com/docs/config-file/config-basic)
51. Customize overview | SpaceXSI Docs - Grok API documentation, [https://docs.grok.com/build/agents-window/customize-cursor](https://docs.grok.com/build/agents-window/customize-cursor)
52. MCP install links | SpaceXSI Docs - Grok API documentation, [https://docs.grok.com/build/agents-window/mcp/install-links](https://docs.grok.com/build/agents-window/mcp/install-links)
53. MCP servers | Mistral documentation, [https://docs.mistral.ai/vibe/code/cli/mcp-servers](https://docs.mistral.ai/vibe/code/cli/mcp-servers)
54. Configuration | Mistral documentation, [https://docs.mistral.ai/vibe/code/cli/configuration](https://docs.mistral.ai/vibe/code/cli/configuration)
55. Config | OpenCode, [https://opencode.ai/docs/config/](https://opencode.ai/docs/config/)
56. Claude Code Skills: How to Create, Install and Use Them (2026), [https://openchamber.dev/blog/claude-code-skills/](https://openchamber.dev/blog/claude-code-skills/)
57. Agent Skills in Claude Code: setup, folders and caveats - QAI, [https://qai.io/docs/agent-skills/agents/claude-code](https://qai.io/docs/agent-skills/agents/claude-code)
58. Agent Skills in Cursor: setup, folders and caveats - QAI, [https://qai.io/docs/agent-skills/agents/cursor](https://qai.io/docs/agent-skills/agents/cursor)
59. how Agent Skills work in Cursor - Cubic.dev, [https://www.cubic.dev/blog/cursor-skills](https://www.cubic.dev/blog/cursor-skills)
60. Skills | OpenCode, [https://opencode.ai/docs/skills/](https://opencode.ai/docs/skills/)
61. Skills and Project Rules | Kimchi Docs, [https://docs.kimchi.dev/docs/coding-skills](https://docs.kimchi.dev/docs/coding-skills)
62. Configuration Reference - ChatGPT Learn, [https://learn.chatgpt.com/docs/config-file/config-reference](https://learn.chatgpt.com/docs/config-file/config-reference)
63. MCP, skills, and AGENTS.md - CodexUse, [https://codexuse.com/docs/mcp/](https://codexuse.com/docs/mcp/)
64. Rules | SpaceXSI Docs - Grok API documentation, [https://docs.grok.com/build/agents-window/rules](https://docs.grok.com/build/agents-window/rules)
65. Mistral Vibe \`config.toml\` guide (reverse engineered by Le Chat), [https://gist.github.com/chris-hatton/6e1a62be8412473633f7ef02d067547d](https://gist.github.com/chris-hatton/6e1a62be8412473633f7ef02d067547d)
66. Which Antigravity skills are worth installing in 2026? - Firecrawl, [https://www.firecrawl.dev/blog/antigravity-skills](https://www.firecrawl.dev/blog/antigravity-skills)
67. Instructions - OpenCode, [https://opencode.ai/docs/instructions/](https://opencode.ai/docs/instructions/)
68. Plugins overview - Claude Code Docs, [https://code.claude.com/docs/en/plugins/overview](https://code.claude.com/docs/en/plugins/overview)
69. Setup Guide - Dev Assist for Cursor CLI - Checkmarx Documentation, [https://docs.checkmarx.com/en/34965-803196-setup-guide---dev-assist-for-cursor-cli.html](https://docs.checkmarx.com/en/34965-803196-setup-guide---dev-assist-for-cursor-cli.html)
70. Bringing MCP Apps to Antigravity, [https://antigravity.google/blog/mcp-apps-in-antigravity/](https://antigravity.google/blog/mcp-apps-in-antigravity/)
71. Host and maintain a marketplace - Claude Code Docs, [https://code.claude.com/docs/en/plugins/host-marketplace](https://code.claude.com/docs/en/plugins/host-marketplace)
72. instant-labs/agent-plugins: Plugins that connect Claude Code, [https://github.com/instant-labs/agent-plugins](https://github.com/instant-labs/agent-plugins)
73. Install skill files - RelationalAI Docs, [https://docs.relational.ai/build/agents/skills/](https://docs.relational.ai/build/agents/skills/)
74. Install Kong Skills | Kong Docs, [https://developer.konghq.com/skills/install/](https://developer.konghq.com/skills/install/)
75. elastic/agent-skills: Official Elastic Skills - GitHub, [https://github.com/elastic/agent-skills](https://github.com/elastic/agent-skills)
76. bug: MCP stdio server fails on Windows when command path, [https://github.com/mistralai/mistral-vibe/issues/536](https://github.com/mistralai/mistral-vibe/issues/536)
77. uv: The Python Tool That Should Have Existed Ten Years Ago, [https://medium.com/@simardeep.oberoi/uv-the-python-tool-that-should-have-existed-ten-years-ago-46ff611195ca](https://medium.com/@simardeep.oberoi/uv-the-python-tool-that-should-have-existed-ten-years-ago-46ff611195ca)
78. Bring your own MCP server — Hedge Layer public beta docs, [https://hedgelayer.ai/docs/bring-your-own-mcp](https://hedgelayer.ai/docs/bring-your-own-mcp)
79. Per-server MCP timeout setting not working - GitHub, [https://github.com/anomalyco/opencode/issues/8701](https://github.com/anomalyco/opencode/issues/8701)
80. Codex | CZUR AI & Automation Documentation, [https://open.czur.com/ai/en/mcp/codex](https://open.czur.com/ai/en/mcp/codex)
81. Critical Issue: Duplicate Skills Loading Causing Context Window, [https://forum.cursor.com/t/critical-issue-duplicate-skills-loading-causing-context-window-waste-and-confusion/150137](https://forum.cursor.com/t/critical-issue-duplicate-skills-loading-causing-context-window-waste-and-confusion/150137)
82. [BUG] Cursor aggressively injects local other agents skills into, [https://forum.cursor.com/t/bug-cursor-aggressively-injects-local-other-agents-skills-into-context-window-consuming-50-tokens-unexpectedly/161691](https://forum.cursor.com/t/bug-cursor-aggressively-injects-local-other-agents-skills-into-context-window-consuming-50-tokens-unexpectedly/161691)
83. Skill Publishing (Grade A) - Claude Skill - Skills Directory, [https://www.skillsdirectory.com/skills/stealth-factory-skill-publishing](https://www.skillsdirectory.com/skills/stealth-factory-skill-publishing)
84. README.md at main · jenchan.biz/agent-skills · Tangled, [https://tangled.org/jenchan.biz/agent-skills/blob/main/README.md](https://tangled.org/jenchan.biz/agent-skills/blob/main/README.md)
85. mempalace/hooks/antigravity/INVESTIGATION.md at develop - GitHub, [https://github.com/MemPalace/mempalace/blob/develop/hooks/antigravity/INVESTIGATION.md](https://github.com/MemPalace/mempalace/blob/develop/hooks/antigravity/INVESTIGATION.md)
86. unknown_url
87. uv workspace: effective management of Python apps - Han's XYZ, [https://han8931.github.io/uv-packages/](https://han8931.github.io/uv-packages/)
88. claude-plugins/docs/development/plugin-development.md at main, [https://github.com/talent-factory/claude-plugins/blob/main/docs/development/plugin-development.md](https://github.com/talent-factory/claude-plugins/blob/main/docs/development/plugin-development.md)
89. Cadasto/plugin-marketplace: Claude Code plugin ... - GitHub, [https://github.com/Cadasto/plugin-marketplace](https://github.com/Cadasto/plugin-marketplace)
90. MCP Security: Securing MCP Tool Calls | Ackuity, [https://ackuity.ai/mcp-security](https://ackuity.ai/mcp-security)
91. 08 Dependency Security Sbom - Tools in Data Science, [https://tds.s-anand.net/2026-09/week-7/08-dependency-security-sbom/](https://tds.s-anand.net/2026-09/week-7/08-dependency-security-sbom/)
92. Preview features | uv - Astral Docs, [https://docs.astral.sh/uv/concepts/preview/](https://docs.astral.sh/uv/concepts/preview/)
93. Commands | uv - Astral Docs, [https://docs.astral.sh/uv/reference/cli/](https://docs.astral.sh/uv/reference/cli/)
94. YouTube Watcher Security Fixture | Claude Code Skill - MCP Market, [https://mcpmarket.com/es/tools/skills/youtube-watcher-security-fixture](https://mcpmarket.com/es/tools/skills/youtube-watcher-security-fixture)
95. Your MCP Server Is an Identity Boundary. Secure It Like One., [https://builder.aws.com/content/3K9PbJz55Wkc5LW8CTEEmKyaRv2/your-mcp-server-is-an-identity-boundary-secure-it-like-one](https://builder.aws.com/content/3K9PbJz55Wkc5LW8CTEEmKyaRv2/your-mcp-server-is-an-identity-boundary-secure-it-like-one)
96. yt-dlp/yt-dlp: A feature-rich command-line audio/video downloader, [https://github.com/yt-dlp/yt-dlp](https://github.com/yt-dlp/yt-dlp)
97. yt-dlp - PyPI, [https://pypi.org/project/yt-dlp/](https://pypi.org/project/yt-dlp/)
98. What Is yt-dlp? How to Use It in Python and the CLI, [https://pythonresources.com/guides/what-is-yt-dlp/](https://pythonresources.com/guides/what-is-yt-dlp/)
99. yt-dlp(1) - Arch Linux manual pages, [https://man.archlinux.org/man/extra/yt-dlp/yt-dlp.1.en](https://man.archlinux.org/man/extra/yt-dlp/yt-dlp.1.en)
100. youtube-transcript-api RequestBlocked / IpBlocked: cloud server fix, [https://transcriptfetch.com/youtube-transcript-api/errors/request-blocked](https://transcriptfetch.com/youtube-transcript-api/errors/request-blocked)
101. youtube-transcript-api IP Blocked: 3 Fixes | EasyTranscriber, [https://www.easytranscriber.com/blog/youtube-transcript-api-ip-blocked](https://www.easytranscriber.com/blog/youtube-transcript-api-ip-blocked)
102. youtube-transcript-api RequestBlocked on AWS - Transcriptyt, [https://transcriptyt.com/errors/requestblocked](https://transcriptyt.com/errors/requestblocked)
103. youtube-transcript-api - PyPI, [https://pypi.org/project/youtube-transcript-api/](https://pypi.org/project/youtube-transcript-api/)
104. How to Get YouTube Transcripts with Python - Glasser, [https://glasser.ai/blog/youtube-transcript-api-python](https://glasser.ai/blog/youtube-transcript-api-python)
105. YouTube Transcript API Not Working? Fixes & Alternatives, [https://videotranscriber.ai/blog/youtube-transcript-api-not-working](https://videotranscriber.ai/blog/youtube-transcript-api-not-working)
106. Transcribe audio and video to text and SRT subtitles with faster, [https://dev.to/picdev/transcribe-audio-and-video-to-text-and-srt-subtitles-with-faster-whisper-2elj](https://dev.to/picdev/transcribe-audio-and-video-to-text-and-srt-subtitles-with-faster-whisper-2elj)
107. [Announcement] External JavaScript runtime now required for full, [https://github.com/yt-dlp/yt-dlp/issues/15012](https://github.com/yt-dlp/yt-dlp/issues/15012)
108. How to run Whisper locally on a Mac · Typd, [https://gettypd.app/blog/run-whisper-locally-mac/](https://gettypd.app/blog/run-whisper-locally-mac/)
109. 用Kiro Skill 打造你的专属AI 工作流：以会议纪要自动生成为例 - AWS, [https://aws.amazon.com/cn/blogs/china/kiro-skill-build-custom-ai-workflow-meeting-minutes-auto-generate/](https://aws.amazon.com/cn/blogs/china/kiro-skill-build-custom-ai-workflow-meeting-minutes-auto-generate/)
110. Faster Whisper transcription with CTranslate2 - GitHub, [https://github.com/SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper)
111. Deploy Whisper v4 and Production ASR on GPU Cloud: Self-Host, [https://www.spheron.network/blog/whisper-v4-asr-gpu-cloud-production-guide/](https://www.spheron.network/blog/whisper-v4-asr-gpu-cloud-production-guide/)
112. Simon Willison on speech-to-text, [https://simonwillison.net/tags/speech-to-text/](https://simonwillison.net/tags/speech-to-text/)
