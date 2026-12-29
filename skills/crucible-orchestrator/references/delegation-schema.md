# Crucible orchestrator delegation schema

Every command, flag, alias, threshold, and path below matches
`packages/crucible/src/crucible/` (cli.py, state.py, claims.py, eval.py,
db.py, search.py, mcp_server.py, paths.py) on branch `crucible/m5`. The CLI
is `crucible`; the stdio MCP server is `crucible-mcp`. Every command accepts
`--root` (a non-blank `CRUCIBLE_ROOT` wins; otherwise the nearest `.git`
entry resolves the root) and emits a deterministic JSON envelope
`{"tool": "crucible", "version": "0.1.0", "command": "...", "ok": true,
"result": {...}}` unless `--format markdown` is passed. `crucible session`
is an alias of `crucible state`.

Id slugs (session ids, node ids, claim ids, handoff task ids) match
`^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`.

## 1. Session bootstrap

```
crucible state init --session-id ID --objective "TEXT"
crucible state status --session-id ID
crucible state list
```

`init` is idempotent and sets status `active`. `status` returns the session
row, compact counts (`dag_nodes`, `sources`, `claims`, `gaps`,
`compressions`, `trials`), all nodes, gaps, compressions, and the layout
pointers. The session layout lives at `.crucible/sessions/<id>/`:
`plan.md`, `todo.md`, `checklist.md`, `traces.jsonl`, `findings/`,
`corpus/`, `trials/`, `logs/`, and the WAL `state.db`.

## 2. Plan gate (before search number one)

Persist `.crucible/sessions/<id>/plan.md` and every node's sufficiency
predicates BEFORE the first `crucible search` call. The plan file is a
layout pointer, not a CLI write target: create it inside the session
directory, then register the predicates through `node-add`.

## 3. Node delegation schema (`state node-add`)

```
crucible state node-add --session-id ID --node-id NID --objective "TEXT" \
  [--parent-id PID | --parent-ids PID]... \
  [--effort-tier solo|comparison|broad] \
  [--negative-boundary B | --negative-boundaries B]... \
  [--sufficiency-criterion C | --sufficiency-criteria C]... \
  [--brief-task TEXT] \
  [--brief-context TEXT | --allowed-tools-and-sources TEXT] \
  [--brief-constraints TEXT] \
  [--brief-deliverable TEXT | --output-format TEXT] \
  [--reliability-score 0.0..1.0]
```

| Flag | Required | Meaning |
| :-- | :-- | :-- |
| `--node-id` | yes | Node id slug; must not already exist; must not list itself as parent |
| `--objective` | yes | Non-blank node objective |
| `--parent-id` | no | Repeatable; every parent must already exist in the session |
| `--effort-tier` | no | `solo` (default), `comparison`, `broad` |
| `--negative-boundary` | no | Repeatable; blank entries rejected |
| `--sufficiency-criterion` | no | Repeatable; blank entries rejected; the per-node sufficiency predicates |
| `--brief-task` | no | Worker brief objective |
| `--brief-context` | no | Worker brief allowed tools and sources (`--allowed-tools-and-sources` alias) |
| `--brief-constraints` | no | Worker brief negative constraints |
| `--brief-deliverable` | no | Worker brief output format (`--output-format` alias) |
| `--reliability-score` | no | QueryDoc reliability, finite, 0.0..1.0 |

The node inserts with status `pending`. `EFFORT_AGENT_SCALING` maps the tier
to the agent count exposed as `effort_agents` on every node read:

| `effort_tier` | `effort_agents` |
| :-- | :-- |
| `solo` | `1 agent` |
| `comparison` | `2-4 agents` |
| `broad` | `10+ agents` |

Node statuses: `pending`, `running`, `completed`, `failed`.

## 4. Four-part worker brief: storage aliases and defaults

The public brief parts map onto the `dag_nodes` columns (state.py
`add_node`); the same values remain readable under the original column
names:

| Brief part (public) | Storage alias (column) | CLI flag | MCP field | Default when blank |
| :-- | :-- | :-- | :-- | :-- |
| objective | `brief_task` | `--brief-task` | `brief_task` | the node objective |
| allowed_tools_and_sources | `brief_context` | `--brief-context` / `--allowed-tools-and-sources` | `brief_context` | empty string |
| negative_boundaries | `brief_constraints` | `--brief-constraints` | `brief_constraints` | `"; "`.join(negative_boundaries) |
| output_format | `brief_deliverable` | `--brief-deliverable` / `--output-format` | `brief_deliverable` | `findings/<node-id>.md` |

`negative_boundaries` and `sufficiency_criteria` also persist as JSON arrays
on the node row, independent of the brief columns.

## 5. Evaluate-then-Grow loop with QueryDoc reliability

```
crucible state node-complete --session-id ID --node-id NID [--reliability-score 0.0..1.0]
```

`node-complete` sets status `completed` and records the QueryDoc reliability
score (finite, 0.0..1.0; `COALESCE` keeps an existing score when the flag is
omitted). The score is accepted at `node-add` time too. Evaluation rule:
check the node's `sufficiency_criteria` against its findings and weigh the
reliability score; when predicates are unmet, GROW the DAG by adding child
nodes with `--parent-id NID` and push a FIFO gap for the missing evidence.
Evaluate first, then grow; never grow past an unevaluated node.

## 6. FIFO gap schema

```
crucible state gap-push --session-id ID [--node-id NID] --description "TEXT"
crucible state gap-pop  --session-id ID
```

- `gap-push` inserts a row with status `open` and id `gap-<16 hex>`;
  `--description` is required and non-blank; `--node-id` must exist when
  given.
- `gap-pop` atomically claims the oldest open gap (`ORDER BY created_at ASC,
  rowid ASC LIMIT 1`), setting status `claimed` and `claimed_at`. The CLI
  result is `{"gap": {...}, "empty": false}`; a drained queue returns
  `{"gap": null, "empty": true}` — a structured result, not an error.
- The completion half, `state.close_gap` (status `closed`, `closed_at`), is a
  Python API only; no CLI or MCP subcommand exposes it on this branch.

## 7. RE-TRAC three-facet compression schema

```
crucible state compress --session-id ID --node-id NID \
  [--conclusion C | --conclusions C]... \
  [--verified-provenance P]... \
  [--pruned-dead-end-query Q | --pruned-dead-end-queries Q]...
```

All three facets are required as non-blank string lists:

| Facet | CLI flag | Column |
| :-- | :-- | :-- |
| conclusions | `--conclusion` | `conclusions` (JSON array) |
| verified provenance | `--verified-provenance` | `verified_provenance` (JSON array) |
| pruned dead-end queries | `--pruned-dead-end-query` | `pruned_dead_end_queries` (JSON array) |

Rows land in the separate `compressions` table with id `cmp-<16 hex>`, so
one node accumulates multiple compression generations without widening the
`dag_nodes` row.

## 8. Evidence claims and Psi adjudication

```
crucible claim add --session-id ID --claim-id CID --source-id SID \
  --quote "VERBATIM" --stance supports|refutes|neutral --aspect-tag TAG \
  [--locator L] [--node-id NID]
crucible claim add --session-id ID --claim JSON ...   # or --claims-file FILE
crucible claim adjudicate --session-id ID [--aspect-tag TAG] [--reference ISO-8601]
```

`claim add` validates every input, then inserts the whole batch in ONE
`BEGIN IMMEDIATE` transaction (unknown source/node ids, duplicate claim ids,
or blank quotes roll the batch back with `CRUCIBLE_CLAIM_INVALID`, exit 2).
Stances: `supports`, `refutes`, `neutral`. `claim adjudicate` scores each
aspect tag with the deterministic Psi scorer and upserts one `conflicts` row
per aspect (id `cfl-<16 hex>`):

- Facets: authority `A` (tiers A=1.0, B=0.7, C=0.4, D=0.1, unknown=0.0),
  corroboration `C` (`min(1, distinct_lineages/3)`; lineage key = folded
  domain else `sha256:<hash>`), recency `R` (`max(0, 1 - age_days/1825)`).
- `S_g = 0.5*A_g + 0.3*C_g + 0.2*R_g` per stance group; `psi = S_supports -
  S_refutes` in [-1, 1].
- Labels: `psi >= 0.15` → `Supported`; `psi <= -0.15` → `Refuted`; otherwise
  `Contested`. Ties and empty evidence stay `Contested` (conflict status
  `open`); nothing forces synthetic consensus.

## 9. Citation audit before synthesis (the only audit commands)

No separate auditor skill exists; the audit is these two real commands, run
against the draft report BEFORE synthesis:

```
crucible claim verify-report --session-id ID [--report-path P | --report-text T] [--fail-on-issues]
crucible eval  fact-check   --session-id ID [--report-path P | --report-text T] [--fail-on-invalid]
```

- `--report-path` resolves inside the session directory
  (`.crucible/sessions/<id>/`); `--report-text` supplies the report inline.
- Citation form: `[claim:<id>]` or `[claim:<id>@<locator>]`.
- `claim verify-report` is READ-ONLY against the ledger. Result:
  `{ok, cited, verified, issues[]}`; issue kinds `unknown_claim` and
  `locator_mismatch` (a carried locator must match the stored locator
  exactly). `--fail-on-issues` raises `CRUCIBLE_CONFLICT` (exit 4) when
  issues exist.
- `eval fact-check` validates citation STRUCTURE offline (no LLM, no
  network). Result: `{valid, cited, verified, violations[]}`; violation kinds
  `orphan_citation`, `locator_mismatch`, `malformed_locator`,
  `invalid_stance`. `--fail-on-invalid` raises `CRUCIBLE_CONFLICT` (exit 4).
- Locator well-formedness per source modality (fact-check):

| Modality | Locator pattern |
| :-- | :-- |
| `youtube` | `<watch-url>?t=<seconds>` (or `&t=`) |
| `web` | `http(s)://` URL (optionally with a `#L<n>` fragment) |
| `pdf` | `page <n>` or `#page=<n>` |
| `repo` | `path#L<n>` or `path:<n>` |

A citation carrying no locator is structurally fine (id resolution only).

## 10. Retrieval commands used by delegated workers

```
crucible search --session-id ID --query "Q"... [--provider auto|parallel|exa|brave|searxng] [--limit 1..50] [--budget TOKENS]
crucible fetch  --session-id ID --url URL [--no-index]
crucible enrich --session-id ID [--mode snowball|ingest-yt] [--seed DOI | --source-id SID] [--provider auto|openalex|semantic_scholar] [--max-rounds N] [--relation-limit N] [--note-path P]
crucible corpus index    --session-id ID --source-id SID
crucible corpus keyword  --session-id ID --query "Q" [--limit N]
crucible corpus semantic --session-id ID --query "Q" [--backend tfidf|lancedb] [--limit N]
crucible corpus read     --session-id ID --chunk-id CID [--agent-id AID]
```

Search defaults: `--provider auto` (first configured of `parallel`, `exa`,
`brave`, `searxng`; keys `PARALLEL_API_KEY` / `EXA_API_KEY` / `BRAVE_API_KEY`
/ `CRUCIBLE_SEARXNG_URL`), `--limit 10` (max 50), `--budget 8192` tokens per
query. A query that exactly matches or reaches token-Jaccard >= 0.8 against
a prior session query is blocked with `CRUCIBLE_DUPLICATE_QUERY` (exit 2).
SERP payloads persist at `corpus/serp/serp-<sha256(normalized)[:16]>.json`;
returns carry source ids and disk pointers only.

## 11. MCP `crucible_session` action set

The MCP tool `crucible_session` exposes the same blackboard with `action`
one of: `init`, `status`, `inspect`, `list`, `node-add`, `node-complete`,
`gap-push`, `gap-pop`, `compress`. Fields mirror the CLI flags:
`objective`, `node_id`, `parent_ids`, `negative_boundaries`,
`sufficiency_criteria`, `effort_tier`, `brief_task`, `brief_context`,
`brief_constraints`, `brief_deliverable`, `reliability_score` (QueryDoc
reliability, 0..1), `description`, `conclusions`, `verified_provenance`,
`pruned_dead_end_queries`. The other seven MCP tools are `crucible_doctor`,
`crucible_search`, `crucible_fetch`, `crucible_enrich`, `crucible_corpus`
(actions `index`, `keyword_search`, `semantic_search`, `chunk_read`),
`crucible_claim` (actions `add`, `adjudicate`, `verify-report`), and
`crucible_trial` (operations `exec-script`, `replicate`, `bfts`, `status`).

## 12. Worked end-to-end sequence

```
crucible state init --session-id s1 --objective "map the evidence base"
# write .crucible/sessions/s1/plan.md, then register predicates:
crucible state node-add --session-id s1 --node-id n1 --objective "find primary sources" \
  --sufficiency-criterion "two independent sources" \
  --negative-boundary "no unsourced claims" \
  --effort-tier comparison \
  --allowed-tools-and-sources "search,fetch,corpus" \
  --output-format "findings/n1.md"
crucible search --session-id s1 --query "primary source registry" --limit 10
crucible state node-complete --session-id s1 --node-id n1 --reliability-score 0.8
crucible state gap-push --session-id s1 --node-id n1 --description "missing replication study"
crucible state gap-pop  --session-id s1
crucible state compress --session-id s1 --node-id n1 \
  --conclusion "registry mapped" --verified-provenance "src-1" \
  --pruned-dead-end-query "obsolete query"
crucible claim add --session-id s1 --claim-id c1 --source-id src-1 \
  --quote "verbatim evidence" --stance supports --aspect-tag coverage \
  --locator "https://example.com/evidence"
crucible claim adjudicate --session-id s1 --aspect-tag coverage
# draft report.md with [claim:c1@https://example.com/evidence] citations, then:
crucible claim verify-report --session-id s1 --report-path report.md --fail-on-issues
crucible eval fact-check   --session-id s1 --report-path report.md --fail-on-invalid
```

## 13. Error and exit-code map

Domain errors print `error [CODE]` plus `remediation:` to stderr, never a
traceback.

| Exit | Codes |
| :-- | :-- |
| 2 | `CRUCIBLE_PATH_UNSAFE`, `CRUCIBLE_SESSION_INVALID`, `CRUCIBLE_CLAIM_INVALID`, `CRUCIBLE_DUPLICATE_QUERY`, `CRUCIBLE_INPUT_INVALID`, `CRUCIBLE_NOTE_INVALID`, `CRUCIBLE_TRIAL_INVALID`, `CRUCIBLE_EVAL_INVALID` |
| 3 | `CRUCIBLE_NOT_IMPLEMENTED`, `CRUCIBLE_PROVIDER_ERROR`, `CRUCIBLE_FETCH_FAILED`, `CRUCIBLE_SANDBOX_TIMEOUT`, `CRUCIBLE_REPRODUCTION_FAILED` |
| 4 | `CRUCIBLE_CONFLICT` |
| 5 | `CRUCIBLE_DOCTOR_FAILED` |
| 6 | `CRUCIBLE_VECTORS_NOT_INSTALLED`, `CRUCIBLE_SANDBOX_NOT_INSTALLED`, `CRUCIBLE_PROVIDER_NOT_CONFIGURED` |
