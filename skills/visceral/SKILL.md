---
name: visceral
description: >-
  This skill should be used when a contributor or agent asks to "run a
  visceral swarm", "coordinate subagents on this repo", "claim work with
  visceral_claim", "plan a multi-agent run", or "why is visceral failing".
  Operates the Visceral zero-daemon swarm orchestrator through its 8 MCP
  tools (visceral_doctor, visceral_recon, visceral_plan, visceral_claim,
  visceral_checkpoint, visceral_run, visceral_verify, visceral_learn) or
  the equivalent visceral CLI commands, coordinating harness subagents
  through the shared sqlite3 state database under .visceral/.
license: MIT
compatibility: Requires Python 3.12+ and the visceral MCP server (visceral-mcp) or the visceral CLI from the vitools-visceral package.
metadata:
  author: Vioxniv
  category: tool-usage
---

# Visceral Swarm Orchestrator

## What Visceral is

Visceral is a zero-daemon, multi-harness subagent swarm orchestrator. All
coordination state lives in a stdlib sqlite3 database at
`<root>/.visceral/state.db` (WAL mode) — no daemon, no network service;
every harness subagent opens the same database file directly.

- `<root>` is the canonical coordination root: a non-blank `VISCERAL_ROOT`
  environment value wins outright; otherwise the nearest `.git` entry above
  the working directory resolves (a linked worktree resolves through its
  `commondir` file to the main checkout), so every checkout of one
  repository shares a single state database.
- `<root>/.visceral/` holds `state.db` (the auto-written `.gitignore`
  ignores only `state.db*`), `plans/<run_id>.md` (rendered plan documents),
  and `learnings.jsonl` (the trackable export).
- The database schema version is 3 (`PRAGMA user_version`), adding the
  `provider_state` table for rolling 5-hour quota windows and rate-limit
  cooldowns; `visceral doctor` reports it and warns on a mismatch (newer
  databases stay forward-compatible, older v1/v2 databases migrate in place).

## When to use Visceral vs fast paths

- Use Visceral when a task needs multiple subagents coordinating over
  shared files: wave planning, file-pattern leases, checkpoints,
  verification, and learnings.
- Do not start a swarm for small, well-specified work. Triage maps a
  Complexity Score of 0-2 to `fast_path` (one worker in the shared root, no
  swarm); scores 3-5 map to `lite_swarm`, 6-12 to `full_swarm`.
- Run `visceral_doctor` (CLI: `visceral doctor`) first when the environment
  is unverified. It checks python >= 3.12, sqlite3 WAL, coordination-root
  resolution, a writable `.visceral` state dir, the schema version, mcp and
  pydantic importability, and git on PATH. The MCP tool returns the report
  even when checks fail; the CLI maps an unhealthy report to exit 5.

## The 4 stages

1. **Recon** — `visceral_recon` / `visceral recon --run-id <id>`: scan the
   workspace root (blocked folders, `.visceral`, and symlinked directories
   pruned; optional validated glob filter), record one finding row per file
   plus a summary row, and create the run row when missing (mode `pending`,
   status `recon`). Re-running recon replaces the run's findings.
2. **Plan** — `visceral_plan` / `visceral plan`: triage the four complexity
   inputs, assign waves deterministically, persist tasks and critiques,
   write `.visceral/plans/<run_id>.md`, and finalize (run status
   `planning` -> `ready`). Fails closed on unresolved `full_swarm` blockers.
3. **Execute** — `visceral_claim` + `visceral_checkpoint`, or the
   `visceral_run` driver: lease a task's patterns, do the work, record
   validated status transitions. Terminal statuses release the leases.
4. **Verify + Learn** — `visceral_verify` + `visceral_learn`: run the
   verifier seam over completed tasks, then record per-pattern learnings
   derived from task outcomes.

Per-stage inputs, steps, outputs, and failure handling are in
`references/stage-playbooks.md`.

## Triage: the Complexity Score (exact rubric)

`visceral_plan` scores four strict-integer inputs (bools and floats are
rejected with `VISCERAL_TRIAGE_INVALID`):

| Input | Points |
| :-- | :-- |
| `estimated_files` (>= 0) | 0-3 files -> 0; 4-8 -> 1; 9-20 -> 2; 21+ -> 3 (cap 3) |
| `cross_module` (level 0-3) | points equal the level (cap 3) |
| `ambiguity_level` (level 0-3) | points equal the level (cap 3) |
| `risk_level` (level 0-3) | points equal the level (cap 3) |

Score = sum of the four contributions (0-12). Mode bands: 0-2 `fast_path`,
3-5 `lite_swarm`, 6-12 `full_swarm`. Isolation: score >= 9 ->
`git_worktree` (each worker gets an isolated worktree); below 9 ->
`shared_root` (workers share the coordination root and rely on file-pattern
leases). The CLI defaults (`--estimated-files 5 --cross-module 1
--ambiguity-level 1 --risk-level 1`) score 4 -> `lite_swarm`.

## MCP tools (bare names; server `visceral`, binary `visceral-mcp`, stdio)

| Tool | Purpose |
| :-- | :-- |
| `visceral_doctor` | Run the offline environment checks; returns the structured report even when checks fail |
| `visceral_recon` | Stage 1: scan the workspace and record findings for a run |
| `visceral_plan` | Stage 2: triage, create the wave plan, and finalize it (fail-closed gate) |
| `visceral_claim` | Stage 3: acquire one file-pattern lease per task pattern and mark the task claimed |
| `visceral_checkpoint` | Stage 3: apply a validated task status transition and record the event |
| `visceral_run` | Stage 3 driver: walk the waves, claim -> worker seam -> checkpoint (`backend="noop"` default, or `backend="subprocess"` with `providers_config`) |
| `visceral_verify` | Stage 4: run the verifier seam over completed tasks (`backend="noop"` default, or `backend="subprocess"` cross-lab verifier + optional `check_cmd`) |
| `visceral_learn` | Stage 4: record outcome-derived per-pattern learnings, optionally exporting `learnings.jsonl` |

Domain failures surface as MCP `ToolError` with the error code contained in
the text. By default (`backend="noop"`), `visceral_run` and `visceral_verify`
use the deterministic offline no-op seams; passing `backend="subprocess"`
activates headless CLI provider routing (`visceral.providers`,
`visceral.dispatch`) with child-environment scrubbing, HTTP 429 cooldown
fallback, lease-containment checks, and cross-vendor verification.

## CLI commands (binary `visceral`)

```sh
visceral doctor [--root PATH] [--json]
visceral status [--run-id ID] [--root PATH] [--json]
visceral quota [--providers-config PATH] [--stage recon|spec|implement|verify] [--root PATH] [--json]
visceral init-agents [--target auto|claude-code|codex|cursor|mistral-vibe|antigravity|opencode] [--root PATH] [--json]
visceral unlock-stale [--root PATH] [--json]
visceral recon --run-id ID [--pattern GLOB ...] [--root PATH] [--json]
visceral plan --run-id ID (--task '<json>' ... | --tasks-file PATH | --from-handoff PATH) \
  [--estimated-files N] [--cross-module N] [--ambiguity-level N] [--risk-level N] [--root PATH] [--json]
visceral resolve-critique --run-id ID --critique-id ID [--critique-id ID ...] [--note TEXT] [--no-finalize] [--root PATH] [--json]
visceral run --run-id ID [--holder-prefix PREFIX] [--backend noop|subprocess] [--providers-config PATH] [--root PATH] [--json]
visceral claim --run-id ID --task-id ID --holder ID [--ttl-seconds 300] [--root PATH] [--json]
visceral checkpoint --run-id ID --task-id ID --status STATUS [--summary TEXT] [--root PATH] [--json]
visceral verify --run-id ID [--verifier-id ID] [--backend noop|subprocess] [--providers-config PATH] [--check-cmd CMD] [--root PATH] [--json]
visceral learn --run-id ID [--export] [--root PATH] [--json]
visceral dispatch --run-id ID (--task '<json>' ... | --tasks-file PATH | --from-handoff PATH) \
  [--providers-config PATH] [--backend noop|subprocess] [--check-cmd CMD] [--export-learnings] [--root PATH] [--json]
visceral --version
```

- `status`, `quota`, and `unlock-stale` are read-only on fresh roots and
  never create the state database when `.visceral/state.db` is absent.
- `dispatch` runs the full waterfall (`recon` -> `plan` -> `run` -> `verify`
  -> `learn`) in one command and emits a structured receipt (`executed`,
  `verified`, `failed`, `provider_assignments`, `cooldowns`,
  `lease_violations`).
- When `--backend subprocess` is selected, child CLI processes run with
  harness-detection markers (`CLAUDECODE`, `CLAUDE_CODE_ENTRYPOINT`,
  `CODEX_HOME`, `CURSOR_AGENT`, `VIBE_HOME`, `ANTIGRAVITY_AGENT`, `OPENCODE`)
  stripped unless listed in `preserve_env`, automatically fall back to the
  next eligible provider on HTTP 429 or quota exhaustion, and fail with
  `lease_violation` details if unleased paths outside `packet.patterns` are
  modified (leaving the working tree intact).
- `checkpoint --status` accepts exactly: `pending`, `claimed`, `completed`,
  `failed`, `skipped`, `verified` (transitions are validated — see the
  graph below).
- All diagnostics go to stderr; stdout carries `--json` payloads or the
  human-readable summary. Domain failures print `error [CODE] message` plus
  a `remediation:` line — never a traceback.

## Lease semantics

- A claim is ONE atomic `BEGIN IMMEDIATE` transaction (`--ttl-seconds`,
  default 300): it acquires one lease per task pattern, flips the task
  `pending` -> `claimed`, and records the `task_claimed` event — all
  commit together or not at all. A concurrent re-plan (itself one write
  transaction) can only land entirely before or entirely after a claim,
  never in between.
- Overlap is decided by segment-aware `patterns_overlap`: `*` matches
  within one path segment, `**` matches across directories (zero or more
  whole segments). Both patterns are NFKC+casefold folded before comparison,
  and the check is conservative — it may report overlap for patterns that
  are disjoint on a case-sensitive filesystem, never the reverse.
- Concurrent claims over overlapping patterns serialize with exactly one
  winner; losers receive `VISCERAL_LEASE_CONFLICT` (exit 4) — the failed
  claim's transaction rolls back, so any patterns it already acquired are
  released with it (no leftovers). A claim also requires a `pending`
  task; claiming a non-pending task raises `VISCERAL_TASK_STATE` before
  any lease is written.
- A task's own patterns never conflict with each other: the overlap check
  excludes leases held by the same `(run_id, task_id, holder)`, so
  self-overlapping patterns (e.g. `src/**` plus `src/auth/login.py`) claim
  cleanly; only leases held by a different task/holder block.
- Terminal task statuses (`completed`, `failed`, `skipped`, `verified`)
  release the task's leases on entry. `visceral unlock-stale` reaps expired
  leases and reports the count.
- Patterns must be relative POSIX globs: no absolute paths, no `..` or `.`
  segments, no empty segments, no blocked folders (`.git`, `.claude`,
  `.codex`, `.cursor`, `.agents`, `.vibe`, `.opencode`, `.ssh`, `.visceral`
  — matched after NFKC+casefold folding), and no literal prefix escaping
  the root through a symlink. `.visceral` is the tool's own coordination
  state directory: workers must never lease or write it (enforced, not
  just template guidance).

## The fail-closed blocker gate

For `full_swarm` plans only, the critic seam (`visceral.planner.CriticFn`,
Python API) records critiques in `plan_critiques` with verdict `blocker`,
`warning`, or `info` and `resolved_at` NULL. `finalize_plan` raises
`VISCERAL_UNRESOLVED_BLOCKERS` (exit 3) naming the blocking critique ids
while any blocker is unresolved; the run stays in `planning`. Resolution is
recorded via `visceral.planner.resolve_critique` (Python API; v0.1.0 exposes
no CLI or MCP surface for it). Non-`full_swarm` modes skip the gate
entirely, and a `full_swarm` plan created without a critic — the CLI/MCP
path — has no critiques and finalizes clean.

## Learning rules

- `visceral_learn` derives per-pattern outcomes from task statuses plus
  each task's latest verification verdict: a task counts as failure when
  its status is `failed` OR its latest `verifications` verdict is
  `failed`; it counts as success only when `completed`/`verified` with no
  failed latest verification (other statuses are excluded). A failed
  verification leaves the task `completed` yet still counts as failure.
  `failure_rate` = failures / total, polarity is `positive` iff
  failure_rate < 0.5, confidence = the majority share.
- Recall uses the `learnings_fts` FTS5 table: the free-text query is
  tokenized into word tokens, each phrase-quoted and OR-ed into a
  metacharacter-safe MATCH expression, ranked by raw `bm25()` ascending
  (more negative = better), tie-broken by `(pattern, polarity)`.
- Anti-pattern inversion: a stored `failure_rate` STRICTLY greater than
  0.60 inverts the effective polarity (exactly 0.60 does not); the stored
  polarity never mutates — inversion appears as `effective_polarity`.
- Decay: effective confidence = `confidence * 0.5 ** (age_days / 90)` — a
  90-day half-life aged from `last_seen` (a re-record refreshes the clock).
- `visceral learn --export` writes `.visceral/learnings.jsonl` (one JSON
  object per line with effective fields, ordered by `(pattern, polarity)`);
  the file stays trackable in git.

## Task status transition graph

- `pending` -> `skipped`; `pending` -> `claimed` only via claim (which holds
  the leases).
- `claimed` -> `completed` or `failed`; `completed` -> `verified`.
- `failed`, `skipped`, `verified` are terminal (no outgoing transitions) and
  release the task's leases.
- Run statuses: `recon` -> `planning` -> `ready`; `visceral run` requires a
  `ready` run. Run modes: `pending` (pre-triage placeholder) or a triage
  mode.

## Error codes

| Code | Exit | Meaning |
| :-- | :-- | :-- |
| `VISCERAL_PLAN_INVALID` | 2 | Invalid plan input: non-slug id, duplicate task id, unknown/duplicate/self dependency, cycle, invalid pattern, duplicate run_id |
| `VISCERAL_TRIAGE_INVALID` | 2 | Invalid triage input: negative files, level outside 0-3, non-integer value |
| `VISCERAL_LEARNING_INVALID` | 2 | Invalid learning record: empty pattern, bad polarity, confidence/failure_rate outside [0, 1] |
| `VISCERAL_BOOTSTRAP_INVALID` | 2 | Invalid init-agents input: unknown target, root resolving to the home, symlink escape, no harness detected under `auto` |
| `VISCERAL_TASK_UNKNOWN` | 2 | Unknown run_id or task_id passed to a stage |
| `VISCERAL_INVALID_HANDOFF` | 2 | Invalid crucible handoff.json input |
| `VISCERAL_CONFIG_INVALID` | 2 | Invalid `providers.toml` path, TOML syntax, schema, or dispatch option |
| `VISCERAL_UNRESOLVED_BLOCKERS` | 3 | Plan finalize refused: unresolved blocker-severity critiques (full_swarm) |
| `VISCERAL_TASK_STATE` | 3 | Invalid task status transition, or a stage called in the wrong predecessor state |
| `VISCERAL_PROVIDER_UNAVAILABLE` | 3 | No eligible CLI provider available for the requested stage |
| `VISCERAL_LEASE_CONFLICT` | 4 | Claim refused by an overlapping active lease held by a different task/holder |
| `VISCERAL_DOCTOR_FAILED` | 5 | One or more offline doctor checks failed (CLI; the MCP tool returns the report instead) |
| `VISCERAL_NOT_A_REPO`, `VISCERAL_INVALID_GITFILE` | 2 | Coordination-root resolution failed (path errors) |
| `VISCERAL_PATTERN_EMPTY` / `_ABSOLUTE` / `_TRAVERSAL` / `_DOT` / `_BLOCKED` / `_ESCAPE` | 2 | Lease-pattern validation failed (surfaced directly or wrapped in `VISCERAL_PLAN_INVALID`) |
| (internal) | 1 | Unexpected internal error |

argparse usage errors also exit 2. Every `VisceralError` carries a
`remediation` string that the CLI prints on stderr.

## References

- `references/stage-playbooks.md` — per-stage playbooks (inputs, steps,
  outputs, failure handling) for Recon, Plan, Execute, and Verify+Learn,
  written for an agent operating the MCP tools and CLI.
- `references/harness-delegation-matrix.md` — the 6 bootstrap targets x 4
  roles matrix for `visceral init-agents`: exact materialized file paths,
  least-privilege tool posture per role, and the auto-detection rules.
- Companion skill `visceral-verify` — the verifier-role workflow for stage 4.
