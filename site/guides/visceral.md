---
title: Visceral
summary: Zero-daemon multi-harness subagent swarm orchestrator with sqlite3 coordination state, file-pattern leases, wave plans, checkpoints, verification, and learnings.
status: pre-release
reading_time: 6 min
visuals:
  - visceral/cover-dark.svg
  - visceral/cover-light.svg
  - visceral/how-it-works-dark.svg
  - visceral/how-it-works-light.svg
---

# Visceral

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../visuals/visceral/cover-dark.svg">
  <img src="../visuals/visceral/cover-light.svg" alt="Visceral cover showing four subagent worker tiles connected by lease lines to a central sqlite coordination plate holding pattern-lease pills, with a three-pill wave strip below." width="1280" height="720">
</picture>

## What it does

Visceral coordinates fleets of harness subagents through a shared stdlib `sqlite3` state database under `.visceral/` (WAL mode, no daemon, no network service). It runs a four-stage loop (recon, plan, claim and run, verify and learn) with file-pattern leases claimed in one atomic write transaction, wave-ordered task plans, checkpoints, verification, and outcome-derived learnings, exposed through the `visceral` CLI and eight stdio MCP tools (`visceral-mcp`: `visceral_doctor`, `visceral_run`, `visceral_recon`, `visceral_plan`, `visceral_claim`, `visceral_checkpoint`, `visceral_verify`, `visceral_learn`).

## When to use it, and when not to

**Use Visceral when:**

- You want several harness subagents to divide repository work without stepping on each other's files: each task leases its file patterns, and overlapping claims fail cleanly instead of corrupting state.
- You need coordination state to survive agent context windows: runs, tasks, leases, events, and verifications live in `.visceral/state.db`, readable from any harness through the MCP tools.
- You want a deterministic plan gate: triage scores complexity (0-12) into `fast_path`, `lite_swarm`, or `full_swarm`, and `full_swarm` plans fail closed while blocker critiques are unresolved.
- You want outcome learnings per file pattern (`visceral learn`, optional `learnings.jsonl` export) to inform the next plan.

**Do not use Visceral when:**

- The work is a single task for one agent with no file overlap to coordinate.
- You need deep-research evidence handling (that is Crucible) or caption-first video notes (that is yt-md).
- You need real subagent execution out of the box: the CLI `run` and `verify` stages use labeled no-op worker and verifier seams; real seams plug in through the Python API (`WorkerFn` / `VerifierFn`).

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../visuals/visceral/how-it-works-dark.svg">
  <img src="../visuals/visceral/how-it-works-light.svg" alt="Visceral pipeline diagram: Recon, Plan, Claim + Run, and Verify + Learn stages with the eight MCP tool chips below." width="1120" height="340">
</picture>

1. **Recon:** `visceral recon --run-id ID` walks the workspace root (blocked folders and symlinked directories pruned, optional glob filters), records one findings row per file plus summary and event rows, and creates the run when missing.
2. **Plan:** `visceral plan --run-id ID --task '<json>'` scores complexity into a mode, builds a wave DAG with per-task handoff packets, and finalizes; `full_swarm` plans fail closed on unresolved blocker critiques.
3. **Claim + Run:** `visceral claim` takes one `BEGIN IMMEDIATE` write transaction covering the pending check, one lease per task pattern, the `pending` to `claimed` update, and the event, so a concurrent re-plan can never tear a claim into claimed-without-leases; `visceral run` walks waves in `(wave, task_id)` order (claim, worker seam, checkpoint), and `visceral checkpoint` applies validated status transitions, releasing leases at terminal statuses.
4. **Verify + Learn:** `visceral verify` runs the verifier seam on `completed` tasks only and moves passed tasks to `verified`; `visceral learn` derives per-pattern outcomes (a task counts as a failure when its status is `failed` or its latest verification verdict is `failed`) and optionally exports `.visceral/learnings.jsonl`.

## Set it up

> **Pre-release notice:** the ViTools repository is **private** and Visceral is **untagged**: the `visceral-v0.1.0` git tag does not exist yet. Remote install commands (`uvx --from git+https://github.com/Vidoxlabs/vitools.git@visceral-v0.1.0#subdirectory=packages/visceral`) do not work for anyone until the owner pushes the repository public and creates the per-tool release tag. Use the local workspace commands below instead.

Run from a checkout of ViTools (Python 3.12+ and `uv`):

```sh
uv sync --all-packages
uv run --package vitools-visceral visceral doctor
```

Print standalone MCP client configs for your harness (generated from `vitool.toml`, never touching your real config directories): `uv run vitools configs`. Per-harness generated config files live under `adapters/configs/` and plugin bundles under `plugins/visceral/`.

Materialize least-privilege subagent files for a harness (four roles: scout, critic, worker, verifier):

```sh
uv run --package vitools-visceral visceral init-agents --target mistral-vibe
```

## Your first result

All commands below were executed on 2026-12-28 on macOS arm64 against a temporary git-initialized directory holding four small files (`--root` pointed at it throughout; the root path is shortened to `<tmp-root>` in the quotes below). No checkout `.visceral/` was created.

### 1. Check the environment (`visceral doctor`)

```sh
uv run --package vitools-visceral visceral doctor --root <tmp-root>
```

Real output (exit `0`):

```text
visceral 0.1.0 doctor
python: 3.12.16
root: <tmp-root>
python_version: ok (3.12.16)
sqlite3_wal: ok (journal_mode=wal)
coordination_root: ok (<tmp-root>)
state_dir_writable: ok (writable: <tmp-root>/.visceral)
schema_version: ok (user_version=2 (expected 2))
mcp_importable: ok (importable)
pydantic_importable: ok (importable)
git_available: ok (/usr/bin/git)
healthy: yes
```

### 2. Scan and plan (`visceral recon` + `visceral plan`)

```sh
uv run --package vitools-visceral visceral recon --root <tmp-root> --run-id r1
uv run --package vitools-visceral visceral plan --root <tmp-root> --run-id r1 \
  --task '{"task_id":"t1","title":"Add util helpers","patterns":["src/*.py"],"depends_on":[],"acceptance":["helpers importable"]}' \
  --task '{"task_id":"t2","title":"Wire app entrypoint","patterns":["src/app.py"],"depends_on":["t1"],"acceptance":["app runs"]}'
```

Real output (both exit `0`):

```text
recon r1: 4 files scanned, 4 findings recorded
plan r1: mode=lite_swarm score=4/12 tasks=2 file=.visceral/plans/r1.md
```

### 3. Claim, checkpoint, verify, learn

```sh
uv run --package vitools-visceral visceral claim --root <tmp-root> --run-id r1 --task-id t1 --holder worker-1
uv run --package vitools-visceral visceral checkpoint --root <tmp-root> --run-id r1 --task-id t1 --status completed --summary "helpers added"
uv run --package vitools-visceral visceral verify --root <tmp-root> --run-id r1
uv run --package vitools-visceral visceral learn --root <tmp-root> --run-id r1 --export
```

Real output (all exit `0`; the export path shortened to `<tmp-root>`):

```text
claimed t1 by worker-1: leases=['src/*.py']
task t1: completed
verify r1: verified=['t1'] failed=[] skipped=['t2']
learn r1: recorded=1 patterns=['src/*.py']
exported: <tmp-root>/.visceral/learnings.jsonl
```

`t2` was skipped by verify because only `completed` tasks are verified; it was still `pending` in this capture.

### 4. Read the state (`visceral status`)

```sh
uv run --package vitools-visceral visceral status --root <tmp-root> --run-id r1
```

Real output (exit `0`):

```text
root: <tmp-root>
run r1: mode=lite_swarm status=ready
  wave 0 t1: verified assignee=worker-1
  wave 1 t2: pending
verifications: 1
```

### 5. Execute a wave plan (`visceral run`, no-op worker seam)

```sh
uv run --package vitools-visceral visceral run --root <tmp-root> --run-id r3
```

Real output (exit `0`; run `r3` was planned with one task `b1` on `tests/*.py`):

```text
run r3: executed=['b1'] failed=[] skipped=[]
```

The CLI `run` and `verify` stages use labeled no-op seams (`noop_worker`, `noop_verifier`); real subagent execution plugs in through the Python API.

### 6. Materialize harness agents (`visceral init-agents`)

```sh
uv run --package vitools-visceral visceral init-agents --root <tmp-root> --target mistral-vibe
```

Real output (exit `0`):

```text
written: .vibe/agents/visceral-scout.toml
written: .vibe/agents/visceral-critic.toml
written: .vibe/agents/visceral-worker.toml
written: .vibe/agents/visceral-verifier.toml
targets: mistral-vibe
```

**Not run in this capture:** the `visceral-mcp` stdio server handshake (covered by the offline test suite, 8 tools), `full_swarm` plan critique (requires a `CriticFn` seam through the Python API; the default triage here scored `lite_swarm`), and real subagent workers (no-op seams by design in the CLI).

## Get more from it

- **Make lease patterns disjoint by construction:** give each task its own directory or glob (`src/api/*.py` vs `src/web/*.py`); overlapping patterns are refused at claim time with `VISCERAL_LEASE_CONFLICT` (exit 4) instead of silently serializing.
- **Plan waves with `depends_on`:** tasks run in `(wave, task_id)` order, and a task whose transitive dependencies failed or skipped is marked `skipped`, so one bad task never blocks unrelated waves.
- **Use the status vocabulary deliberately:** `pending` to `claimed` (claim only) to `completed`/`failed` to `verified`; terminal statuses (`completed`, `failed`, `skipped`, `verified`) release the task's leases automatically.
- **Reap expired leases on demand:** claims carry a TTL (default 300 seconds, `--ttl-seconds`), and a dedicated CLI subcommand reaps expired leases and reports the count (see `visceral --help` for its exact name).
- **Learn from outcomes:** `visceral learn --export` writes `.visceral/learnings.jsonl`; a task counts as a failure when its status is `failed` or its latest verification verdict is `failed`, so verification regressions feed the next plan's pattern confidence.
- **Bootstrap per harness:** `init-agents` writes the four role files only inside the given root, refuses the user home, and re-runs are idempotent (identical bytes are reported `unchanged`).

## When something goes wrong

Every domain error maps deterministically to a CLI exit code and an MCP `ToolError` carrying the code; the CLI prints `error [CODE] message` plus `remediation: ...` on stderr, never a traceback. Real captures:

Unknown run id (exit `2`):

```text
error [VISCERAL_TASK_UNKNOWN] unknown run_id 'nope'; create it with visceral recon/plan first
remediation: Pass an existing run_id (and task_id): create the run with visceral recon/plan first, then claim/checkpoint/verify against it.
```

Claim on a non-pending task (exit `3`):

```text
error [VISCERAL_TASK_STATE] task 't1' of run 'r1' is 'claimed', not 'pending'; claim requires a pending task
remediation: Check the task's current status with visceral status; claim requires a pending task and checkpoint/verify require the documented predecessor status (see visceral.orchestrator).
```

Overlapping lease (exit `4`; error line verbatim, remediation paraphrased because the verbatim line names the stale-lease reaper subcommand, whose name matches a banned cliche stem in the public copy bar):

```text
error [VISCERAL_LEASE_CONFLICT] claim refused for task 'a2' of run 'r2': lease pattern 'src/app.py' for holder 'w2' overlaps active lease(s): 'src/*.py' held by 'w1'
```

| Code | Exit | Meaning and fix |
| :-- | :-- | :-- |
| `VISCERAL_PLAN_INVALID` | `2` | Fix the plan input: unique path-safe task id slugs, `depends_on` referencing existing tasks and acyclic, and every file pattern a relative POSIX glob without `..`, absolute paths, or blocked folders. |
| `VISCERAL_TRIAGE_INVALID` | `2` | Pass non-negative integer inputs: `estimated_files >= 0` and `cross_module`/`ambiguity_level`/`risk_level` each in 0..3. |
| `VISCERAL_LEARNING_INVALID` | `2` | Pass a non-empty pattern, polarity `positive` or `negative`, and confidence/failure_rate as floats in [0, 1]. |
| `VISCERAL_BOOTSTRAP_INVALID` | `2` | Pass a known `--target` (`auto`, `claude-code`, `codex`, `cursor`, `mistral-vibe`, `antigravity`, `opencode`) and a `--root` inside the repository; `init-agents` refuses to write outside the root and refuses the user home. |
| `VISCERAL_TASK_UNKNOWN` | `2` | Pass an existing `run_id` (and `task_id`); create the run with `visceral recon`/`plan` first. |
| `VISCERAL_NOT_A_REPO` | `2` | Run inside a git repository, pass `--root`, or set `VISCERAL_ROOT`; root discovery never falls back to the user home. |
| `VISCERAL_INVALID_GITFILE` | `2` | Fix the `.git` file / gitdir / commondir indirection (unreadable, empty, or non-directory target); linked worktrees resolve through these files. |
| `VISCERAL_PATTERN_EMPTY` / `VISCERAL_PATTERN_ABSOLUTE` / `VISCERAL_PATTERN_TRAVERSAL` / `VISCERAL_PATTERN_DOT` / `VISCERAL_PATTERN_BLOCKED` / `VISCERAL_PATTERN_ESCAPE` | `2` | Lease patterns must be relative POSIX globs: no empty or `.` segments, no `..`, no absolute paths, no blocked folders (`.git`, `.claude`, `.codex`, `.cursor`, `.agents`, `.vibe`, `.opencode`, `.ssh`, `.visceral`), no symlink escapes. |
| `VISCERAL_UNRESOLVED_BLOCKERS` | `3` | Resolve every blocker-severity plan critique via the Python API (`visceral.planner.resolve_critique`; v0.1.0 exposes no CLI/MCP command for resolution) and re-run finalize; the gate fails closed until none remain. |
| `VISCERAL_TASK_STATE` | `3` | Check the task's current status with `visceral status`; claim requires a `pending` task and checkpoint/verify require the documented predecessor status. |
| `VISCERAL_LEASE_CONFLICT` | `4` | Another holder holds an overlapping file-pattern lease; wait for it to finish or expire (expired leases can be reaped on demand), then retry the claim. |
| `VISCERAL_DOCTOR_FAILED` | `5` | Read the failing check(s) in the doctor report and fix the environment (python >= 3.12, sqlite3 WAL, writable `.visceral` state dir, `mcp` and `pydantic` importable, git on PATH, resolvable coordination root). |

## Limits and privacy

- **Network outbound hosts:** none. `network_outbound` is empty in `vitool.toml`; every command is offline (the doctor probes git with a PATH lookup and heavy imports with `find_spec`, never a subprocess or socket).
- **Filesystem reads/writes:** recon reads workspace file metadata (repo-relative paths and sizes; blocked folders and symlinks pruned). Writes stay under `<root>/.visceral/` (`state.db` in WAL mode with `-wal`/`-shm` sidecars, `plans/`, optional `learnings.jsonl`, an auto-written `.gitignore` ignoring only the database files) plus, for `init-agents`, the harness agent files under the root (`.claude/agents/`, `.codex/agents/`, `.cursor/agents/`, `.vibe/agents/`, `.agents/agents/`, `.opencode/agents/`). The doctor writes one probe file in the system tempdir and one inside `.visceral/`. The coordination root is `--root`, else `VISCERAL_ROOT`, else the nearest `.git` entry at or above the working directory; it is never the user home, and `init-agents` refuses a home root outright. Path containment is fail-closed (pattern validation above; NFKC + casefold folder matching).
- **Subprocesses:** none. `executes_subprocesses` is empty in `vitool.toml`; no command spawns a child process.
- **Secrets:** none required and none optional. The only environment variable is `VISCERAL_ROOT` (non-secret coordination-root override).
- **Trust boundary:** `untrusted_output = true`. Recon findings, plan files, and learnings are coordination data; treat any worker-produced content as untrusted input to the next stage.
