# ViTools build status

Last updated: 2026-12-26 (M0 complete)
Current branch: `build/foundation`
Repository: https://github.com/Vioxniv/vitools (private)

## Environment (recorded 2026-12-26)

| Tool | Version | Notes |
| :-- | :-- | :-- |
| git | 2.54.0 (Apple Git-157) | |
| uv | 0.14.0 | Installed via Homebrew with owner approval (was missing; build prompt stop condition) |
| python3 | 3.12.16 via `uv python install 3.12` | System python3 is 3.9.6; uv-managed 3.12 used for all work |
| node | v26.15.1 | |
| npx | 11.21.3 | |
| gh | 2.108.0 | Authenticated as Vioxniv, scopes: gist, read:org, repo, workflow |
| ffmpeg | MISSING | Recorded per limit 6; yt-md tests run offline, doctor reports it |
| deno | MISSING | Recorded per limit 6; doctor reports it |

## Milestones

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| M0 Setup | done | (this commit) | — |
| M1 Core and validation | not started | — | uv workspace, schemas, vitools-core manifest/validate/list, AGENTS.md, CLAUDE.md, docs/security.md, ci.yml, release.yml |
| M2 Generator and adapters | not started | — | sync, configs, drift check, 8 adapters, golden tests, docs/install.md |
| M3 Scaffolders, smoke, meta-skills | not started | — | new/new-skill/new-bundle/bump/smoke/check, vitools-meta bundle, 3 meta-skills |
| M4 yt-md | not started | — | pipeline, CLI, MCP server, doctor, yt-md + roblox-video-miner skills |
| M5 Integration | not started | — | full sync + check, Inspector, git+file install, SBOM, schema validation |
| M6 Review and handoff | not started | — | self-review, draft PR, CI check, docs/reports/VITOOLS-01.md |

## Plan

1. M0: bootstrap (done in this commit).
2. M1–M4 implemented in order on `build/foundation`, each behind its gate
   command set; sub-sessions used with disjoint file ownership, work checked
   by the orchestrator before merge.
3. M5 integration, M6 review + draft PR + handoff report.

## Resume instructions for a fresh session

Read `docs/vitools-rfc.md` (full spec) and the VITOOLS-01 build prompt
corrections recorded in `docs/decisions.md`. Run
`uv run vitools check` (once M3 lands) or the per-milestone gate commands
listed in the build prompt. Never edit generated files (`plugins/**`,
marketplace catalogs, `adapters/configs/**`, `skills.sh.json`,
`docs/catalog.md`) by hand; run `uv run vitools sync` instead.
