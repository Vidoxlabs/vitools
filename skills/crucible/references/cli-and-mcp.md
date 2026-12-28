# Crucible CLI and MCP reference

## Output and root selection

Every CLI command accepts `--json` and `--format json|markdown`. JSON is the
default and has this deterministic envelope:

```json
{"tool":"crucible","version":"0.1.0","command":"state init","ok":true,"result":{}}
```

`--format markdown` is explicit human-oriented output. The envelope `ok` flag
is false for an unhealthy doctor report (exit 5). Diagnostics use stderr.
A non-blank `CRUCIBLE_ROOT` selects the root; `--root PATH` is the per-command
override. Session commands also accept `--session-id ID`; the suppressed
positional session spelling remains an alias. `session` aliases `state`.

## CLI commands

### Doctor and state

- `crucible doctor [--root PATH]` runs offline readiness checks and never
  creates `.crucible/`.
- `crucible state init --session-id ID [--objective TEXT]` provisions a session.

**Session-creation rule (explicit init only).** `state init` (CLI) and
`crucible_session` action `init` (MCP) are the ONLY session-creation paths.
Every other command requires an existing session: an unknown session id
fails with `CRUCIBLE_SESSION_INVALID` (exit 2) naming the id and creates
zero files or directories — read-only commands included. Pure-read commands
(`state status`, `corpus keyword`/`semantic`, `claim verify-report`,
`trial status`, `eval fact-check`; MCP `status`/`inspect`,
`keyword_search`/`semantic_search`, `verify-report`, trial `status`) open
the existing `state.db` read-only. Initialize the session before any other
command.

- `crucible state status --session-id ID` returns the session, nodes, gaps,
  compressions, counts, and layout pointers. `crucible state list` lists sessions.
- `crucible state node-add --session-id ID --node-id ID --objective TEXT`
  accepts repeated `--parent-id` (alias `--parent-ids`), `--negative-boundary`
  (alias `--negative-boundaries`), and `--sufficiency-criterion` (alias
  `--sufficiency-criteria`). `--effort-tier` is `solo`, `comparison`, or
  `broad`; `--reliability-score` is 0..1. Brief flags are `--brief-task`,
  `--brief-context` (alias `--allowed-tools-and-sources`),
  `--brief-constraints`, and `--brief-deliverable` (alias `--output-format`).
- `crucible state node-complete --session-id ID --node-id ID` accepts an
  optional `--reliability-score`.
- `crucible state gap-push --session-id ID --description TEXT [--node-id ID]`
  appends a gap. `crucible state gap-pop --session-id ID` claims the oldest
  open gap and returns `empty: true` when none exists.
- `crucible state compress --session-id ID --node-id ID` accepts repeated
  `--conclusion`, `--verified-provenance`, and `--pruned-dead-end-query`.
- `crucible state ingest-yt --session-id ID --note-path PATH` ingests a note.
- `crucible state handoff-visceral --session-id ID [--objective TEXT]`
  accepts repeated `--task JSON` or `--tasks-file PATH` and writes handoff.json;
  the session must already be initialized.

### Retrieval and corpus

- `crucible search --session-id ID [--query TEXT]... [POSITIONAL_QUERY...]`
  accepts `--provider auto|parallel|exa|brave|searxng`, `--limit N`, and
  `--budget TOKENS`. The default budget is 8,192 tokens per query.
- `crucible fetch --session-id ID --url URL` indexes fetched Markdown by
  default; `--no-index` disables chunking.
- `crucible enrich --session-id ID --mode snowball|ingest-yt` accepts `--seed`,
  `--source-id`, `--provider auto|openalex|semantic_scholar`, `--max-rounds`,
  `--relation-limit`, and `--note-path`.
- `crucible corpus index --session-id ID --source-id ID` chunks stored content.
- `crucible corpus keyword --session-id ID --query TEXT [--limit N]` runs FTS5
  BM25. `crucible corpus semantic` adds `--backend tfidf|lancedb`; tfidf is the
  deterministic default and lancedb requires the vectors extra.
- `crucible corpus read --session-id ID --chunk-id ID [--agent-id ID]` returns
  the chunk and same-source neighbors with per-agent read tracking.

### Claims, trials, and evaluation

- `crucible claim add --session-id ID` accepts one claim through `--claim-id`,
  `--source-id`, `--quote`, `--stance supports|refutes|neutral`, `--aspect-tag`,
  `--locator`, and `--node-id`, or a batch through repeated `--claim JSON` and
  `--claims-file PATH`. The batch is atomic.
- `crucible claim adjudicate --session-id ID [--aspect-tag TAG] [--reference
  ISO_8601]` computes Psi verdicts. `crucible claim verify-report --session-id
  ID (--report-path PATH | --report-text TEXT) [--fail-on-issues]` is read-only.
- `crucible trial exec-script --session-id ID --items-path PATH --script-path
  PATH` accepts `--trial-id`, `--timeout-seconds`, and `--backend
  local|e2b|modal`. Items files contain 1..100 JSON or JSONL items.
- `crucible trial replicate --session-id ID --stage plan|spec|reproduce`
  accepts `--plan-json`, `--specs-json`, `--materials-json`, and
  `--reproduce-script`, plus the common trial flags. Stages cannot skip.
- `crucible trial bfts --session-id ID --stage
  preliminary|tuning|agenda|ablation` accepts `--decisions-json`,
  `--num-drafts`, `--max-debug-depth`, `--debug-prob`, `--max-steps`,
  `--node-id`, `--component`, `--with-json`, and `--without-json`.
- `crucible trial status --session-id ID --trial-id ID` reads persisted state.
- `crucible eval hake-gain --baseline PATH --candidate PATH` accepts aliases
  `--without` and `--with`, plus `--require-promotion`. This command has no
  `--root` or session flags.
- `crucible eval fact-check --session-id ID (--report-path PATH |
  --report-text TEXT) [--fail-on-invalid]` validates citation structure offline.

## MCP tools

The stdio server is `crucible-mcp`; `CRUCIBLE_ROOT` selects its root. Every
tool has `ToolAnnotations`; domain failures become `ToolError` with the stable
Crucible code. Successful outputs contain ids, stable relative disk pointers,
and compact structured summaries.

| Tool | Operations and distinctive inputs |
| :-- | :-- |
| `crucible_doctor` | Offline `root` readiness report; read-only and non-mutating. |
| `crucible_session` | `action`: `init`, `status`, `inspect`, `list`, `node-add`, `node-complete`, `gap-push`, `gap-pop`, `compress`. Inputs mirror the state CLI using `parent_ids`, `negative_boundaries`, `sufficiency_criteria`, `brief_task`, `brief_context`, `brief_constraints`, `brief_deliverable`, `conclusions`, `verified_provenance`, and `pruned_dead_end_queries`. |
| `crucible_search` | `session_id`, `query`, `limit` 1..50, `provider`; returns source ids and SERP pointers. |
| `crucible_fetch` | `session_id`, `url`; fetches through the waterfall and indexes by default. |
| `crucible_enrich` | `mode`, `seed`, `source_id`, `provider`, `max_rounds` 1..10, `note_path`. |
| `crucible_corpus` | `action`: `index`, `keyword_search`, `semantic_search`, `chunk_read`; inputs include `query`, `source_id`, `chunk_id`, `agent_id`, `backend`, and `limit` 1..50. |
| `crucible_claim` | `action`: `add`, `adjudicate`, `verify-report`; batch input is a JSON array in `claims_json`, or single-claim fields. Audit input is `report_text` or session-relative `report_path`. |
| `crucible_trial` | `operation`: `exec-script`, `replicate`, `bfts`, `status`; stage inputs use the same JSON field names as the CLI, with `timeout_seconds` in (0, 600] and bounded BFTS controls. |

Every MCP tool except `crucible_session` action `init` and `crucible_doctor`
requires an existing session (same rule as the CLI): an unknown `session_id`
returns a `ToolError` containing `CRUCIBLE_SESSION_INVALID` and creates
nothing.

Session effort mapping is `solo` = 1 agent, `comparison` = 2-4 agents, and
`broad` = 10+ agents. Claim adjudication persists a conflict row for each
verdict; Contested remains open, while Supported and Refuted resolve it.
Citation verification and fact-checking do not mutate the claim ledger.
