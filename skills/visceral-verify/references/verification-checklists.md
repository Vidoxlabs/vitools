# Visceral verification checklists

Concrete checklists for the verifier role, per stage and task type. Every
check maps to a real Visceral surface: the `visceral` CLI, the 8 MCP tools
(bare names), or the sqlite3 state database under `<root>/.visceral/`
(tables `runs`, `tasks`, `recon_findings`, `plan_critiques`, `leases`,
`verifications`, `events`, `learnings`). All facts match
`packages/visceral/src/visceral/` (schema version 2).

## Environment and schema checks (run first)

- [ ] `visceral doctor` (or `visceral_doctor`) reports `healthy: yes` —
      per-check `ok` flags: `python_version` (>= 3.12), `sqlite3_wal`,
      `coordination_root`, `state_dir_writable`, `schema_version`,
      `mcp_importable`, `pydantic_importable`, `git_available`.
- [ ] `schema_version` detail shows `user_version=2` (the current
      `SCHEMA_VERSION`); a mismatch appears in `warnings` (newer databases
      are forward-compatible, older ones migrate at connect).
- [ ] The coordination root resolves as expected (`VISCERAL_ROOT` override
      or `.git` discovery; linked worktrees share the main checkout's
      `.visceral/state.db`).
- [ ] CLI unhealthy report maps to exit 5 `VISCERAL_DOCTOR_FAILED`; the MCP
      tool still returns the report — read the per-check flags either way.

## Stage 1 — Recon checklist

- [ ] The run row exists (`visceral status --run-id ID` lists it) with
      status `recon` (recon-created) or later.
- [ ] `recon_findings` holds one `file` row per scanned file plus one
      `summary` row for the run; re-recon replaced (not duplicated) prior
      findings.
- [ ] `events` contains `recon_started` and `recon_completed` for the run.
- [ ] Blocked folders (`.git`, `.claude`, `.codex`, `.cursor`, `.agents`,
      `.vibe`, `.opencode`, `.ssh`), `.visceral`, and symlinked directories
      were pruned from the scan.

## Stage 2 — Plan checklist

- [ ] The run reached status `ready` (run statuses: `recon` -> `planning`
      -> `ready`); `visceral status` shows the triage `mode`
      (`fast_path`/`lite_swarm`/`full_swarm`).
- [ ] The plan document exists at `.visceral/plans/<run_id>.md` and matches
      the database (the database is the source of truth; the .md is a
      rendered artifact written after the commit).
- [ ] Every task has a final `wave`; within one wave no two tasks have
      overlapping file patterns (intra-wave overlap auto-deferral).
- [ ] **Blockers resolved**: for `full_swarm` runs, no `plan_critiques` row
      has `verdict = 'blocker'` with `resolved_at IS NULL` — otherwise
      finalize fails closed with `VISCERAL_UNRESOLVED_BLOCKERS` (exit 3).
      (CLI/MCP-created plans carry no critiques; the critic seam is
      Python-API only in v0.1.0.)
- [ ] `events` contains `plan_created` and `plan_finalized` (plus
      `critique_recorded`/`critique_resolved` when a critic ran).
- [ ] Each task's Handoff Packet is persisted in `tasks.meta_json`
      (run_id, task_id, title, patterns, wave, depends_on, acceptance,
      mode).

## Stage 3 — Execute checklist (per task)

- [ ] Status transitions followed the validated graph: `pending ->
      claimed` (via claim only), `claimed -> completed`/`failed`, `pending
      -> skipped`; no invalid transition was accepted (`VISCERAL_TASK_STATE`
      would have raised, exit 3).
- [ ] **Leases released**: no row in `leases` remains for tasks in a
      terminal status (`completed`, `failed`, `skipped`, `verified`) —
      terminal entry deletes the task's leases; `visceral status` lists
      only active leases, and `visceral unlock-stale` reaps expired ones.
- [ ] Every claim has a matching `task_claimed` event and every transition
      a `task_checkpoint` event (with `from`/`to`/`summary` in the payload).
- [ ] The driver pass recorded `execute_completed` with its
      `executed`/`failed`/`skipped` lists; tasks with failed/skipped
      transitive dependencies were marked `skipped`.
- [ ] Worker output stayed inside the leased patterns (workers never run
      shell checks; those belong to the verifier).

## Stage 4 — Verify checklist (per completed task)

- [ ] Only `completed` tasks were verified; every other task appears in the
      `VerifySummary.skipped` list.
- [ ] Each verification has a `verifications` row (verifier id, status
      `passed`/`failed`, `evidence_json`) and a `task_verified` event.
- [ ] Passed tasks transitioned `completed -> verified`; failed
      verifications left the task `completed` with the evidence recorded.
- [ ] Acceptance criteria from the task's Handoff Packet were checked
      against real evidence (over MCP/CLI the no-op verifier seam passes
      without checks — treat its output as a labeled no-op, not as proof).
- [ ] A raising verifier was contained as a `failed` outcome (error text in
      the evidence), not a crashed pass.

## Stage 4 — Learn checklist

- [ ] `visceral_learn` ran after verification; `events` contains
      `learnings_recorded` with the count and pattern list.
- [ ] Learnings were derived per the outcome rule: a task counts as
      failure when its status is `failed` OR its latest verification
      verdict is `failed`; success only for `completed`/`verified` tasks
      with no failed latest verification; per pattern, `failure_rate` =
      failures / total and polarity is `positive` iff failure_rate < 0.5.
- [ ] With `--export`, `.visceral/learnings.jsonl` exists (one JSON object
      per line, ordered by `(pattern, polarity)`, with effective fields) and
      stays trackable — the state-dir `.gitignore` ignores only `state.db*`.
- [ ] Recall sanity: a stored `failure_rate` strictly greater than 0.60
      shows an inverted `effective_polarity`; confidence reflects the
      90-day half-life decay aged from `last_seen`.

## Final run-level checklist

- [ ] `visceral status --run-id ID` shows every task in a terminal status
      (`completed`, `failed`, `skipped`, `verified`) with no active leases
      left behind.
- [ ] The `events` log tells the whole story: `recon_*` -> `plan_*` ->
      `task_claimed`/`task_checkpoint` -> `execute_completed` ->
      `task_verified` -> `learnings_recorded`.
- [ ] No error codes remain unexplained in the run record; each
      `VisceralError` carries its code, exit code, and remediation.
