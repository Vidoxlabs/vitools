---
name: visceral-verify
description: >-
  This skill should be used when a contributor or agent asks to "verify a
  visceral run", "check task completion against acceptance criteria",
  "validate checkpoint evidence", or "why did visceral_verify fail".
  Operates the Visceral verification stage through the visceral_verify MCP
  tool or the visceral verify CLI command: completed-tasks-only
  verification against the verifications table, the checkpoint status
  transition graph, and the concrete checklists in
  references/verification-checklists.md.
license: MIT
compatibility: Requires Python 3.12+ and the visceral MCP server (visceral-mcp) or the visceral CLI from the vitools-visceral package.
metadata:
  author: Vioxniv
  category: tool-usage
---

# Visceral Verify (verifier role)

## Purpose

Verify a Visceral swarm run against its plan: confirm that every task
reached a verified state, that checkpoint evidence backs each completion
claim, and that the run's leases, events, and learnings are consistent.
This skill is the stage-4 companion to the `visceral` tool-usage skill; the
verifier role it describes is one of the four roles materialized by
`visceral init-agents` (`visceral-verifier`: Read, Glob, Grep, Bash —
read-only plus run checks, never Write/Edit).

## How `visceral_verify` works

- Call `visceral_verify` with `run_id`, optional `verifier_id` (default
  `visceral-verifier`), optional `backend` (`"noop"` default or
  `"subprocess"`), optional `providers_config`, and optional `check_cmd`;
  CLI equivalent: `visceral verify --run-id ID [--verifier-id ID]
  [--backend noop|subprocess] [--providers-config PATH] [--check-cmd CMD]
  [--json]`.
- The stage runs the VerifierFn seam over the run's **`completed` tasks
  only**; tasks in any other status are reported in the summary's `skipped`
  list and are never verified.
- Each outcome records a row in the `verifications` table (`verification_id`,
  `run_id`, `task_id`, `verifier`, `status` = `passed`/`failed`,
  `evidence_json`, `created_at`) plus a `task_verified` event.
- A **passed** verification transitions the task `completed -> verified`.
  A **failed** verification is recorded (row + event) while the task stays
  `completed` — it is not retried or rolled back automatically.
- A raising VerifierFn is contained: the exception is recorded as a
  `failed` outcome with the error in the evidence, and the pass continues.
- By default (`backend="noop"`), MCP and CLI verification use the documented
  **no-op verifier seam**, passing every completed task without running
  external checks (unless `check_cmd` is provided, which runs via
  `shlex.split` with `shell=False`). When `backend="subprocess"` is passed,
  `CrossLabVerifier` reads each task's worker `vendor` from dispatch metadata
  and selects a read-only verifier provider with `exclude_vendors={worker_vendor}`
  so a task is never verified by the same model lab that implemented it when
  a second lab is available, combining optional `check_cmd` execution with a
  read-only diff and acceptance audit.
- The returned `VerifySummary` lists `verified`, `failed`, and `skipped`
  task ids.

## Checkpoint status transition graph

`visceral_checkpoint` / `visceral checkpoint --status` accepts exactly the
six statuses `pending`, `claimed`, `completed`, `failed`, `skipped`,
`verified`, and validates every transition against this graph
(`visceral.orchestrator`):

- `pending` -> `skipped` (dependency failed or was skipped).
- `pending` -> `claimed` — **only via claim**, which holds the leases.
- `claimed` -> `completed` or `failed`.
- `completed` -> `verified` (the verification pass above).
- `failed`, `skipped`, `verified` are terminal: no outgoing transitions.

Entering a terminal status (`completed`, `failed`, `skipped`, `verified`)
releases the task's leases. Any other transition raises
`VISCERAL_TASK_STATE` (exit 3). Run statuses move `recon` -> `planning` ->
`ready`; verification does not require a particular run status, but the
tasks it verifies must have been planned and executed first.

## When verification fails

- The failed outcome is preserved as evidence: a `verifications` row with
  status `failed` and a `task_verified` event; the task remains
  `completed` (visible via `visceral status --run-id ID`).
- **Leases**: unaffected by verification itself — the task's leases were
  already released when it entered `completed` (a terminal status).
  Verification holds no leases.
- **Learnings**: `visceral_learn` derives per-pattern outcomes from task
  statuses plus each task's latest verification verdict — a task counts as
  failure when its status is `failed` OR its latest `verifications`
  verdict is `failed`; success only when `completed`/`verified` with no
  failed latest verification (other statuses excluded). A task whose
  verification failed remains `completed`, yet counts as a failure in
  that derivation. The derived `failure_rate` (failures / total) is
  stored per `(pattern, polarity)`;
  at recall, a stored `failure_rate` STRICTLY greater than 0.60 inverts the
  learning's effective polarity (exactly 0.60 does not), and confidence
  decays with a 90-day half-life aged from `last_seen`.
- Re-verification is possible only after a new `completed -> verified`
  transition opportunity exists; a `verified` task is terminal and is
  reported `skipped` by later verify passes.

## Verification procedure

1. Run `visceral doctor` (or `visceral_doctor`) when the environment is
   unverified; read the per-check `ok` flags (the MCP tool returns the
   report even when checks fail; the CLI exits 5 on an unhealthy report).
2. Inspect the run with `visceral status --run-id ID` (read-only; never
   creates the state database): task statuses, active leases, and the
   verification count.
3. Run the checklists in `references/verification-checklists.md` for the
   stages under review.
4. Call `visceral_verify` and read the `VerifySummary`; investigate every
   id in `failed` via the `verifications` rows and `task_verified` events.
5. Call `visceral_learn` (with `--export` when a trackable
   `.visceral/learnings.jsonl` is wanted) so outcomes feed future triage.

## Error codes relevant to verification

| Code | Exit | Meaning |
| :-- | :-- | :-- |
| `VISCERAL_TASK_UNKNOWN` | 2 | Unknown run_id (or task_id): create the run with recon/plan first |
| `VISCERAL_TASK_STATE` | 3 | Invalid status transition, or a stage called in the wrong predecessor state (for example `run` on a non-`ready` run) |
| `VISCERAL_LEASE_CONFLICT` | 4 | A claim was refused by an overlapping active lease (execution-stage contention surfaced during verification of claimed work) |
| `VISCERAL_UNRESOLVED_BLOCKERS` | 3 | The plan never finalized: unresolved full_swarm blocker critiques (verification cannot start from an unfinalized plan) |
| `VISCERAL_DOCTOR_FAILED` | 5 | One or more offline doctor checks failed (CLI; the MCP tool returns the report instead) |
| `VISCERAL_PLAN_INVALID` | 2 | The run has no valid plan metadata (a recon-only run cannot be verified against a plan) |
| `VISCERAL_CONFIG_INVALID` | 2 | Invalid `providers.toml` path, schema, or `check_cmd` quoting |
| `VISCERAL_PROVIDER_UNAVAILABLE` | 3 | No eligible verifier CLI provider available for stage `verify` |
| (internal) | 1 | Unexpected internal error |

Every `VisceralError` carries a `remediation` string; the CLI prints
`error [CODE] message` plus `remediation: ...` on stderr, and MCP failures
surface as `ToolError` with the code contained in the text.

## References

- `references/verification-checklists.md` — concrete checklists per stage
  and task type: plan finalized, blockers resolved, leases released, events
  recorded, learnings exported, schema/version checks via `visceral doctor`.
- Companion skill `visceral` — the tool-usage skill for the whole swarm
  (triage rubric, lease semantics, the 8 MCP tools, the CLI commands).
