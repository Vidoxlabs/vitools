# Visceral stage playbooks

Per-stage playbooks for an agent operating the Visceral MCP tools (bare
names, server `visceral`) or the equivalent `visceral` CLI commands. Every
fact here matches `packages/visceral/src/visceral/orchestrator.py`,
`planner.py`, `triage.py`, and `cli.py`. All stages take a coordination
root: an explicit `root` argument / `--root PATH`, else the root resolved
from the server or shell cwd (`VISCERAL_ROOT` wins, then `.git` discovery).
All diagnostics go to stderr; `--json` payloads go to stdout.

## Stage 1 — Recon (`visceral_recon` / `visceral recon`)

**Inputs**

- `run_id` (required, path-safe slug `^[A-Za-z0-9][A-Za-z0-9._-]*$`).
- `patterns` / repeatable `--pattern GLOB` (optional): repo-relative POSIX
  globs restricting the scan; each is validated root-aware
  (`visceral.paths.validate_rel_pattern`).

**Steps**

1. Run `visceral_doctor` first on an unverified environment.
2. Call `visceral_recon` with the run id and optional patterns.
3. Read the returned `ReconSummary` (`run_id`, `files_scanned`,
   `findings_recorded`, `patterns`).

**Behavior (exact)**

- Walks the root with blocked folders (`.git`, `.claude`, `.codex`,
  `.cursor`, `.agents`, `.vibe`, `.opencode`, `.ssh`, `.visceral`) and
  symlinked directories pruned; symlinked files are skipped. `.visceral`
  (the coordination state directory) is also a blocked lease-pattern
  target: patterns naming it are rejected at plan/claim time.
- Creates the `runs` row when missing (mode `pending`, status `recon`) so
  findings satisfy their foreign key; re-running recon on the same run
  REPLACES its findings.
- Records one `recon_findings` row per file (kind `file`, with
  `size_bytes` in `detail_json`) plus one `summary` row; emits
  `recon_started` and `recon_completed` events.

**Outputs**: `ReconSummary`; findings queryable in the state database.

**Failure handling**

- Invalid pattern -> `VISCERAL_PLAN_INVALID` (exit 2) quoting the original
  path-error code (`VISCERAL_PATTERN_*`).
- Root resolution failure -> `VISCERAL_NOT_A_REPO` / `VISCERAL_INVALID_GITFILE`
  (exit 2). Set `VISCERAL_ROOT` or pass `--root` inside a git repository.

## Stage 2 — Plan (`visceral_plan` / `visceral plan`)

**Inputs**

- `run_id` (required slug) and `tasks`: a list of task specs with keys
  `task_id` (slug), `title` (non-empty), `patterns` (list of validated
  globs), `depends_on` (list of existing task ids), `acceptance` (list of
  strings). CLI: repeatable `--task '<json object>'` and/or `--tasks-file
  <path>` (a JSON list).
- Triage inputs: `estimated_files` (>= 0), `cross_module`,
  `ambiguity_level`, `risk_level` (each 0-3). CLI defaults 5/1/1/1 (score 4
  -> `lite_swarm`).

**Steps**

1. Call `visceral_plan` with the run id, tasks, and triage inputs.
2. Read the returned `PlanResult`: `mode`, `score`, `isolation_mode`,
   `plan_file`, `tasks` (each with its final `wave`), `critiques`.
3. Read the rendered plan document at `.visceral/plans/<run_id>.md` (written
   atomically after the database commit; the database is the source of
   truth).

**Behavior (exact)**

- `assess_complexity` maps the four inputs to score/mode/isolation (rubric
  in SKILL.md); invalid inputs raise `VISCERAL_TRIAGE_INVALID` (exit 2).
- Wave assignment: Kahn topological sort drawing the ready set in ascending
  `task_id` order; each task takes the smallest wave strictly above every
  dependency's wave with no already-placed task in that wave whose patterns
  overlap (any pair via `patterns_overlap`) — intra-wave overlap
  auto-deferral, deterministic by `task_id`. Cycles raise
  `VISCERAL_PLAN_INVALID` naming one concrete cycle.
- `create_plan` runs with `existing_run_ok=True`: a recon-created run is
  upgraded in place (`created_at` preserved, prior tasks/critiques
  replaced); a duplicate run id otherwise raises `VISCERAL_PLAN_INVALID`.
- `finalize_plan` moves the run `planning` -> `ready` and emits
  `plan_finalized`. For `full_swarm` only, any unresolved blocker-severity
  critique raises `VISCERAL_UNRESOLVED_BLOCKERS` (exit 3) and the run stays
  `planning`. The CLI/MCP path passes no critic, so CLI/MCP-created plans
  have no critiques; the critic seam (`CriticFn`) and blocker resolution
  (`visceral.planner.resolve_critique`) are Python-API only in v0.1.0.
- Events: `plan_created`, `critique_recorded`, `critique_resolved`,
  `plan_finalized`. Each task's Worker Handoff Packet (run_id, task_id,
  title, patterns, wave, depends_on, acceptance, mode) is persisted as JSON
  in `tasks.meta_json`.

**Outputs**: `PlanResult` + `.visceral/plans/<run_id>.md`.

**Failure handling**

- Bad task spec, duplicate/unknown/self dependency, cycle, invalid pattern,
  duplicate run id -> `VISCERAL_PLAN_INVALID` (exit 2) with a remediation
  naming the fix.
- Unresolved full_swarm blockers -> `VISCERAL_UNRESOLVED_BLOCKERS` (exit 3):
  resolve every blocker critique (Python API) and re-run finalize.
- A recon-only run has no plan metadata; loading it as a plan raises
  `VISCERAL_PLAN_INVALID` ("plan it first").

## Stage 3 — Execute (`visceral_claim` + `visceral_checkpoint`, or `visceral_run`)

**Inputs**

- Claim: `run_id`, `task_id`, `holder` (worker id), `ttl_seconds` (default
  300). CLI: `visceral claim --run-id ID --task-id ID --holder ID
  [--ttl-seconds 300]`.
- Checkpoint: `run_id`, `task_id`, `status` (one of `pending`, `claimed`,
  `completed`, `failed`, `skipped`, `verified`), `summary` (optional note).
- Run driver: `run_id`, `holder_prefix` (default `worker`).

**Steps (manual claim path)**

1. Call `visceral_claim`; on success the returned `ClaimResult` carries the
   holder, the acquired `leases` (one per pattern), and the Handoff Packet.
2. Perform the task's work, modifying only files matching the leased
   patterns.
3. Call `visceral_checkpoint` with the outcome status (`completed` or
   `failed` from `claimed`; `skipped` from `pending`) and a summary.

**Steps (driver path)**

1. Call `visceral_run` on a finalized (`ready`) run. It walks waves in
   `(wave, task_id)` order over the handoff packets: claim -> WorkerFn ->
   checkpoint, per task.
2. Read the returned `ExecuteSummary` (`waves`, `executed`, `failed`,
   `skipped`).

**Behavior (exact)**

- Claim is one atomic `BEGIN IMMEDIATE` transaction: one lease per
  pattern, the conditional `pending -> claimed` status update
  (rowcount-checked), and the `task_claimed` event all commit together
  or not at all. An overlapping active lease held by a different
  task/holder raises `VISCERAL_LEASE_CONFLICT` (exit 4); the rolled-back
  transaction releases any patterns already acquired for that claim (no
  leftovers). A task's own self-overlapping patterns never conflict
  with each other (same `run_id`+`task_id`+`holder` is excluded from the
  overlap check). Concurrent claims serialize at `BEGIN IMMEDIATE` with
  exactly one winner; a claim on a non-`pending` task raises
  `VISCERAL_TASK_STATE` (exit 3) before any lease is written. A
  concurrent re-plan (itself one write transaction) can only land
  entirely before or entirely after a claim — never in between.
- Checkpoint validates transitions against the graph: `pending -> skipped`;
  `pending -> claimed` only via claim; `claimed -> completed`/`failed`;
  `completed -> verified`; terminal statuses (`completed`, `failed`,
  `skipped`, `verified`) release the task's leases on entry. Invalid
  transitions raise `VISCERAL_TASK_STATE`. Each checkpoint records a
  `task_checkpoint` event; claims record `task_claimed`.
- The driver requires run status `ready` (else `VISCERAL_TASK_STATE`);
  tasks already past `pending` are skipped (idempotent re-run); tasks with
  a failed/skipped transitive dependency are marked `skipped`; a raising
  WorkerFn is contained as a `failed` outcome; claim conflicts fail the run
  fast. An `execute_completed` event is recorded. Over MCP/CLI the driver
  uses the documented no-op worker seam (records completion without side
  effects); plug a real `WorkerFn` via the Python API.

**Outputs**: `ClaimResult`, `TaskState`, `ExecuteSummary`.

**Failure handling**

- Unknown run/task -> `VISCERAL_TASK_UNKNOWN` (exit 2): create the run with
  recon/plan first.
- Lease conflict -> wait for the holder to finish or the lease to expire;
  `visceral unlock-stale` reaps expired leases; then retry the claim.
- Wrong predecessor status -> `VISCERAL_TASK_STATE` (exit 3): inspect with
  `visceral status [--run-id ID]`.

## Stage 4 — Verify + Learn (`visceral_verify` + `visceral_learn`)

**Inputs**

- Verify: `run_id`, `verifier_id` (default `visceral-verifier`).
- Learn: `run_id`, `export` (bool; CLI `--export`).

**Steps**

1. Call `visceral_verify`; read the returned `VerifySummary` (`verified`,
   `failed`, `skipped` task-id lists).
2. Call `visceral_learn` (with `export` to also write
   `.visceral/learnings.jsonl`); read the returned `LearnSummary`
   (`recorded`, `patterns`, `export_path`).
3. Inspect the full picture with `visceral status [--run-id ID]` (read-only;
   never creates the state database).

**Behavior (exact)**

- Verify runs the VerifierFn seam on `completed` tasks only; other tasks are
  reported in `skipped`. Each outcome records a `verifications` row
  (verifier id, status `passed`/`failed`, evidence JSON) plus a
  `task_verified` event. Passed tasks transition `completed -> verified`;
  failed verifications are recorded while the task stays `completed`. A
  raising VerifierFn is contained as a `failed` outcome. Over MCP/CLI the
  no-op verifier seam passes without running checks; plug a real
  `VerifierFn` via the Python API. See the companion skill `visceral-verify`
  and its `references/verification-checklists.md`.
- Learn derives per-pattern outcomes from task statuses plus each task's
  latest verification verdict: a task counts as failure when its status is
  `failed` OR its latest `verifications` verdict is `failed`; it counts as
  success only when `completed`/`verified` with no failed latest
  verification (other statuses excluded); per pattern, `failure_rate` =
  failures / total (rounded to 3 decimals), polarity `positive` iff
  failure_rate < 0.5, confidence = majority share (rounded to 3). Records
  via `record_learning` (upsert by
  `(pattern, polarity)`), emits `learnings_recorded`, and optionally exports
  `.visceral/learnings.jsonl` (trackable; the state-dir `.gitignore`
  ignores only `state.db*`).

**Outputs**: `VerifySummary`, `LearnSummary`, `StatusReport`.

**Failure handling**

- Unknown run -> `VISCERAL_TASK_UNKNOWN` (exit 2).
- Verification failures do not roll back the run: the evidence stays in
  `verifications` and the events log; the task remains `completed` but
  counts as a FAILURE in the learn derivation (its latest verification
  verdict is `failed`). A stored learning whose `failure_rate` is
  strictly greater than 0.60 has its effective polarity inverted at recall.
