---
name: crucible
description: >-
  Use when a request mentions "Crucible", "crucible state init", "crucible claim adjudicate", or "research blackboard". Do not use when a task needs only ordinary web search, a Visceral swarm, or yt-md transcription without Crucible state. Operates the zero-daemon CLI and eight MCP tools for sessions, evidence, corpus retrieval, claims, and trials.
license: MIT
compatibility: Requires Python 3.12+ and the vitools-crucible package.
metadata:
  author: Vioxniv
  category: tool-usage
---

# Crucible

## Use when

Use this skill for Crucible research sessions, `.crucible/` state, evidence
claims or citation audits, A-RAG queries, or sandboxed trials. The CLI is
`crucible`; stdio MCP is `crucible-mcp`. Run `crucible doctor --json` on an
unverified environment.

## Do not use when

Do not use this skill for stateless work, a Visceral file-lease swarm, or
yt-md transcription alone.

## Blackboard layout

Non-blank `CRUCIBLE_ROOT` wins; otherwise the nearest `.git` entry resolves
the root. `.crucible/sessions/<id>/` holds `plan.md`, `todo.md`,
`checklist.md`, `traces.jsonl`, `state.db`, `findings/`, `corpus/`, `trials/`,
and `logs/`. SQLite uses WAL and `BEGIN IMMEDIATE` transactions.

`state init` is the ONLY creation path; other commands require an existing
session — an unknown id fails `CRUCIBLE_SESSION_INVALID` (exit 2), creating
nothing. `state status` inspects; `state list` lists. Nodes
store parents, sufficiency, boundaries, effort `solo|comparison|broad`,
reliability, and four brief fields. `state gap-push`/`gap-pop` rotate FIFO
gaps; `state compress` stores conclusions, verified provenance, and pruned
dead-end queries.

## CLI and MCP reference

| Surface | Real operations |
| :-- | :-- |
| State | `init`, `node-add`, `node-complete`, `gap-push`, `gap-pop`, `compress`, `ingest-yt`, `handoff-visceral`, `status`, `list` |
| Retrieval | `search`, `fetch`, `enrich`; provider, budget, round, and relation flags are in `references/cli-and-mcp.md` |
| Corpus | `index`, `keyword`, `semantic` (`tfidf` default; `lancedb` needs `[vectors]`), `read` with agent id |
| Claims | `add`, `adjudicate` (Psi: `Supported|Contested|Refuted`; ties stay Contested), `verify-report` (read-only) |
| Trials | `exec-script`, `replicate` (`plan|spec|reproduce`), `bfts` (`preliminary|tuning|agenda|ablation`), `status` |
| Evaluation | `eval hake-gain` (paired gain and regressions), `eval fact-check` (offline structure) |

MCP tools are `crucible_doctor`, `crucible_session`, `crucible_search`,
`crucible_fetch`, `crucible_enrich`, `crucible_corpus`, `crucible_claim`, and
`crucible_trial`. Corpus MCP actions are `index`, `keyword_search`,
`semantic_search`, and `chunk_read`; claim MCP actions are `add`,
`adjudicate`, and `verify-report`. External text stays untrusted; corpus
reads track tokens per agent without double-counting re-reads.

## Handoff contracts

`state handoff-visceral --session-id ID --objective TEXT --task JSON` writes
`.crucible/sessions/<id>/handoff.json` atomically. Manifest keys are
`schema_version: "1.0"`, `tool: "crucible"`, `session_id`, `objective`,
`generated_at`, and `visceral_plan` (`target: "visceral"`, `instruction`,
`tasks`). Each task is `task_id`, `objective`, `file_patterns`,
`acceptance_criteria`; patterns are safe relative paths.

`state ingest-yt --note-path PATH` (or `enrich --mode ingest-yt`) verifies
`video_id`, `source_url`, `title`, and lowercase 64-hex `sha256` frontmatter
against the body. Optional `<note-stem>.timeline.json` has schema `"1.0"`, a
matching `video_id`, and `chapters` (`title`, `start_seconds`). Locators use
`<watch-url>?t=<seconds>` or `&t=` with an existing query; fragments strip,
seconds round half-up, negatives clamp to 0.

## Error codes

Domain errors print `error [CODE]` and `remediation:` to stderr, never a
traceback. Argparse usage errors exit 2; internal errors exit 1.

| Exit | Codes |
| --: | :-- |
| 2 | `CRUCIBLE_PATH_UNSAFE`, `CRUCIBLE_SESSION_INVALID`, `CRUCIBLE_CLAIM_INVALID`, `CRUCIBLE_DUPLICATE_QUERY`, `CRUCIBLE_INPUT_INVALID`, `CRUCIBLE_NOTE_INVALID`, `CRUCIBLE_TRIAL_INVALID`, `CRUCIBLE_EVAL_INVALID` |
| 3 | `CRUCIBLE_NOT_IMPLEMENTED`, `CRUCIBLE_PROVIDER_ERROR`, `CRUCIBLE_FETCH_FAILED`, `CRUCIBLE_SANDBOX_TIMEOUT`, `CRUCIBLE_REPRODUCTION_FAILED` |
| 4 | `CRUCIBLE_CONFLICT` |
| 5 | `CRUCIBLE_DOCTOR_FAILED` |
| 6 | `CRUCIBLE_VECTORS_NOT_INSTALLED`, `CRUCIBLE_SANDBOX_NOT_INSTALLED`, `CRUCIBLE_PROVIDER_NOT_CONFIGURED` |

## References

`references/cli-and-mcp.md` carries flags and action details. Companion skills
cover orchestration, worker authority tiers, and PaperCoder/BFTS. MCP outputs
contain ids, pointers, and structured summaries.
