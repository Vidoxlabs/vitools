# PaperCoder and BFTS Trial Specification

Deep reference for the `crucible-trial` skill. Every rule below mirrors the
implementation in `packages/crucible/src/crucible/` (`trial.py`, `eval.py`,
`sandbox.py`, `cli.py`, `mcp_server.py`, `claims.py`, `state.py`) and the
owner choices recorded in `docs/decisions.md`. All stage inputs are
caller-scripted: the calling agent supplies plan/spec/decision JSON through
the CLI flags or the `crucible_trial` MCP tool, mapped onto
`trial.StaticReplicatePolicy` / `trial.QueueBFTSPolicy`. No LLM runs inside
the tool; the runner owns validation, bounds, persistence, and execution.

## Surfaces

- CLI binary `crucible` (nested subcommands, deterministic JSON envelope on
  stdout by default; `--format markdown` is the only human-oriented mode).
- stdio MCP binary `crucible-mcp`; the trial tool is `crucible_trial` with
  `operation` in `exec-script|replicate|bfts|status`. Claim tools:
  `crucible_claim` with `action` in `add|adjudicate|verify-report`.
- Evaluation is CLI-only in M5: `crucible eval hake-gain` and
  `crucible eval fact-check` (no `crucible_eval` MCP tool exists).

Every trial command takes `--session-id ID` (required) and `--root PATH`
(optional; a non-blank `CRUCIBLE_ROOT` wins, else the nearest `.git` entry
resolves the root). Artifacts live under
`.crucible/sessions/<id>/trials/<trial_id>/` and are returned as
session-relative pointers `trials/<trial_id>/...`.

## Technique 1: exec-script (Code Mode fan-out)

`crucible trial exec-script --items-path PATH --script-path PATH
[--timeout-seconds 30.0] [--backend local|e2b|modal]` (MCP:
`crucible_trial` operation `exec-script` with `items_path`, `script_path`).

- Items file: JSON array or JSONL, 1..100 items (production fan-outs are
  10-100; the bound accepts small fixtures). Empty or malformed input raises
  `CRUCIBLE_TRIAL_INVALID` (exit 2).
- The UNTRUSTED script is seeded into the sandbox as `trial_script.py` plus
  `items.json`, then invoked ONCE PER ITEM as
  `python -I trial_script.py item-<i>.json` (isolated mode, argument lists
  only, stdin DEVNULL, secret-stripped env, per-item wall-clock timeout with
  process-tree kill).
- The RUNNER authors each item status: exit 0 -> `processed`, non-zero ->
  `failed`, timeout -> `timeout`. A hostile script cannot forge its own
  summary. Structured summary: `trials/<trial_id>/summary.json`; raw
  per-item logs: `trials/<trial_id>/logs/item-<i>.stdout.txt` /
  `.stderr.txt`. Returned previews are `wrap_untrusted`-wrapped and bounded
  at 2000 chars (`PREVIEW_CHARS`).
- Status machine: `pending -> running -> completed`. Any timed-out item makes
  the CLI raise `CRUCIBLE_SANDBOX_TIMEOUT` (exit 3).

## Technique 2: replicate (PaperCoder three-stage clean room)

A persisted state machine `pending -> planned -> specified -> reproduced |
reproduction_failed`. Stage transitions are validated: out-of-order calls
(stage skipping) raise `CRUCIBLE_TRIAL_INVALID` (exit 2), and every
transition is recorded in `trial_events` (listed in insertion order, rowid).

### Stage 1 — plan (`replicate_plan`)

CLI: `crucible trial replicate --stage plan --plan-json JSON` (MCP: same
stage with `plan_json`). The plan JSON shape:
`{"files": [{"path": str, "depends_on": [str]}], "config": {...},
"data_files": [str]}`.

- Validation (`_validate_plan`, fail-closed): at least one file; every path
  a valid relative POSIX path; no duplicate paths; every `depends_on` entry
  must reference a file declared EARLIER in the list (dependency-ordered
  build sequence); every `data_files` entry a valid relative path.
- Writes `trials/<trial_id>/plan.json` (files + config + data_files) and
  `trials/<trial_id>/config.yaml` (pyyaml `safe_dump`, sort_keys). Status
  -> `planned`. Returns the new `trial_id`.

### Stage 2 — spec (`replicate_spec`)

CLI: `crucible trial replicate --stage spec --trial-id ID --specs-json JSON`
(MCP: same). The specs JSON shape:
`[{"path": str, "spec_markdown": str, "content": str}]`.

- Requires technique `replicate` and status `planned`; loads the persisted
  `plan.json` from disk (missing plan -> `CRUCIBLE_TRIAL_INVALID`).
- Writes one `trials/<trial_id>/specs/<safe_name>.md` per declared file,
  where `safe_name = path.replace("/", "__") + ".md"`, plus
  `trials/<trial_id>/specs.json` persisting the full FileSpec list (path,
  spec_markdown, content) so stage 3 consumes stored artifacts instead of
  re-invoking the policy. Status -> `specified`. Returns the spec paths.

### Stage 3 — reproduce (`replicate_reproduce`)

CLI: `crucible trial replicate --stage reproduce --trial-id ID
--materials-json JSON --reproduce-script TEXT [--timeout-seconds N]`
(MCP: same; `materials_json` shape `{"<path>": "<content>"}`; the CLI/MCP
flag default is 30.0, the Python function default is 120.0).

- Requires status `specified`; loads `plan.json` and `specs.json` from disk
  (missing specs.json -> `CRUCIBLE_TRIAL_INVALID`: run the spec stage
  first). Every declared file must appear in `materials` (missing materials
  -> `CRUCIBLE_TRIAL_INVALID`).
- The clean room is a FRESH `LocalCleanEnvSandbox` tempdir holding ONLY the
  declared files (contents from `materials`) plus `reproduce.sh` — no
  interactive state, no stage-1/2 artifacts (`plan.json`, `config.yaml`,
  `specs/` never leak in; proven by an `ls -A` test). The shell is found via
  `shutil.which("sh")` then `shutil.which("bash")`; with no POSIX shell the
  stage raises `CRUCIBLE_TRIAL_INVALID` (documented Windows limitation).
- Runs `[shell, "reproduce.sh"]` with the wall-clock timeout. Exit 0 and not
  timed out -> status `reproduced`, classification `success`. Otherwise ->
  status `reproduction_failed` plus a deterministic classification. Raw
  logs: `trials/<trial_id>/reproduce.stdout.txt` /
  `reproduce.stderr.txt`; structured verdict:
  `trials/<trial_id>/reproduce_result.json` (`status`, `classification`,
  `returncode`, `timed_out`). The CLI maps `reproduction_failed` to
  `CRUCIBLE_REPRODUCTION_FAILED` (exit 3).

### Failure classification (`classify_reproduction_failure`)

Deterministic rules over the combined stdout+stderr, with FIXED precedence —
Rule A is checked FIRST and ties go to Rule A:

- **Rule A -> `author_ambiguity_or_missing_data`**: the output references a
  config-declared DATA file (`plan.data_files` — the authors' data is
  missing or ambiguous, not an extraction bug), OR the output shows a
  missing-file signature (`"No such file or directory"`, `"cannot find"`,
  `"not found"`) for a path that is NOT one of the declared build files.
- **Rule B -> `extraction_or_build_error`** (default): the output shows a
  Python/shell error signature (`"Traceback (most recent call last)"`,
  `"SyntaxError"`, `"ImportError"`, `"ModuleNotFoundError"`, `"NameError"`,
  `"command not found"`), or the run failed without matching Rule A — a
  build/extraction problem unless evidence points at missing author data.

## Technique 3: bfts (Best-First Tree Search, four stages)

Tree state lives in `trial_nodes` (node_id, parent_id, stage, status,
metrics_json, debug_depth). Node ids are deterministic:
`<trial_id>-n<seq>`. Stage order is enforced: `pending -> preliminary ->
tuning -> agenda -> ablation -> completed`.

CLI: `crucible trial bfts --stage STAGE ...` (MCP: `crucible_trial`
operation `bfts` with `stage`). Caller-scripted decisions pass via
`--decisions-json` (draft/debug metric records, or agenda child-metric
lists) mapped onto `trial.QueueBFTSPolicy`; an exhausted queue raises
`CRUCIBLE_TRIAL_INVALID`.

### Stage 1 — preliminary (`bfts_preliminary`)

`--stage preliminary --num-drafts N --decisions-json '[{"score": ...}, ...]'`.
Spawns `num_drafts` root implementations, each in its own sandbox `fork()`
(the BFTS branching seam). Bound: `1 <= num_drafts <= 8`
(`MIN_DRAFTS`/`MAX_DRAFTS`). Each root node is inserted with stage
`preliminary`, status `drafted`, `debug_depth` 0, parent NULL.

### Stage 2 — tuning (`bfts_tuning`)

`--stage tuning --trial-id ID --max-debug-depth N --debug-prob F
--decisions-json '[{...}, ...]'`. For each existing node (ordered by
node_id), a debug chain grows while `debug_depth < max_debug_depth` AND an
RNG draw is STRICTLY below `debug_prob` (`draw() < debug_prob`; a draw equal
to the probability does NOT debug). Bounds: `0 <= max_debug_depth <= 10`,
`0.0 <= debug_prob <= 1.0`. The RNG seam is injectable and NEVER the global
`random`; the default is a per-run `random.Random(0)`. Each debug generation
inserts a child node (stage `tuning`, status `debugged`, depth + 1).
Reaching `max_debug_depth` stops debugging that node; `debug_prob = 0.0`
never debugs.

### Stage 3 — agenda (`bfts_agenda`)

`--stage agenda --trial-id ID --max-steps N --decisions-json '[[{...}], ...]'`.
Best-first expansion: each step expands the not-yet-expanded node with the
highest `metrics["score"]` (ties by node_id ascending; a node missing a
numeric `score` fails closed with `CRUCIBLE_TRIAL_INVALID`). Expansion adds
the policy's children as `agenda`-stage nodes (status `expanded`, inheriting
the parent's `debug_depth`). The loop halts exactly at `max_steps` total
expansions or when no expandable node remains. Bound:
`1 <= max_steps <= 100`.

### Stage 4 — ablation (`bfts_ablation`)

`--stage ablation --trial-id ID --node-id ID --component NAME --with-json
'{"score": ...}' --without-json '{"score": ...}'`. Records the
component-strip CAUSAL DELTA: `delta = with_score - without_score` (scores
default to 0.0 when the `score` key is absent). The component must be
non-empty and the node id must exist. The ablation record
(`node_id`, `component`, `with_score`, `without_score`, `delta`) is appended
to `result_json` under `ablations`; status -> `completed`.

Inspect any trial with `crucible trial status --trial-id ID` (MCP operation
`status`): returns the record, tree nodes, events, and the artifact pointer
`trials/<trial_id>`.

## Aspect adjudication (Psi conflict scorer)

Claims carry a stance of `supports`, `refutes`, or `neutral`
(`claims.STANCES`) plus an `aspect_tag`. `crucible claim adjudicate
[--aspect-tag TAG] [--reference ISO-8601]` (MCP: `crucible_claim` action
`adjudicate`) scores each aspect deterministically — the Support group
(supports stances) against the Skeptic group (refutes stances); neutral
claims are counted but never scored:

- Per stance group g: `S_g = 0.5*A_g + 0.3*C_g + 0.2*R_g`, where A_g is the
  max authority-tier weight in the group (A=1.0, B=0.7, C=0.4, D=0.1,
  unknown=0.0), C_g = `min(1, distinct_lineages/3)` (lineage key = folded
  source domain, else `sha256:<content hash>`; circular same-domain or
  same-content sources count once), R_g = max per-claim recency
  `max(0, 1 - age_days/1825)` against the reference instant.
- `psi = S_supports - S_refutes` in [-1, 1]. Labels: `psi >= 0.15` ->
  `Supported`; `psi <= -0.15` -> `Refuted`; anything between — including
  exact ties and empty evidence — stays `Contested`. Ties are PRESERVED as
  Contested, never forced into synthetic consensus.
- `Supported`/`Refuted` verdicts resolve the upserted `conflicts` row;
  `Contested` verdicts keep it `open`.

## Read-only citation binding

Two read-only audits bind report citations `[claim:<id>]` /
`[claim:<id>@<locator>]` to the claims ledger (SELECTs only; report prose is
never mutated):

- `crucible claim verify-report [--report-path PATH | --report-text TEXT]
  [--fail-on-issues]` (MCP: `crucible_claim` action `verify-report`) —
  `claims.audit_report_citations`: unknown claim ids and locator mismatches
  are reported as issues.
- `crucible eval fact-check [--report-path PATH | --report-text TEXT]
  [--fail-on-invalid]` — `eval.validate_report_structure`: adds
  per-modality locator well-formedness (youtube: `<watch-url>?t=<seconds>`;
  web: an http(s) URL; pdf: `page <n>` or `#page=<n>`; repo: `path#L<n>` or
  `path:<n>`) -> `malformed_locator`, and stance-label validity ->
  `invalid_stance`; unknown ids -> `orphan_citation`. A citation carrying no
  locator is structurally fine. The verdict is `valid` exactly when no
  violations exist. No LLM, no network.

## Offline Hake-gain evaluation

`crucible eval hake-gain --baseline PATH --candidate PATH
[--require-promotion]` (CLI-only; `--baseline`/`--without` and
`--candidate`/`--with` are alias spellings). Both files are JSON
`{"cases": [{"case_id": str, "passed": bool}, ...]}` and must pair EXACTLY
(same case-id sets, same lengths).

- Gain: `g = (pass_with - pass_without) / (1 - pass_without)` over the
  paired pass rates (fractions of cases).
- `pass_without == 1.0` makes `g` UNDEFINED (division by zero; the baseline
  already passes everything) -> `CRUCIBLE_EVAL_INVALID` (exit 2), fail
  closed with a clear message rather than silent inf/nan. Rates outside
  [0, 1], empty result sets, and mismatched case-id sets are likewise
  rejected.
- PROMOTION REQUIRES `g > 0` AND zero regressions (no previously-passing
  case may fail with the candidate). Boundary-tested: `g = 0` exactly ->
  reject; `g > 0` with one regression -> reject; `g > 0` with zero
  regressions -> promote. `--require-promotion` turns a rejected verdict
  into `CRUCIBLE_CONFLICT` (exit 4). Fully offline and deterministic.

## Sandbox backends and optional-dependency guards

Every execution goes through the `SandboxBackend` seam
(`run`/`fork`/`write_file`/`python_argv`).

- `backend="local"` (default): `LocalCleanEnvSandbox`, zero-dep — disposable
  tempdir per instance; `fork()` returns a fresh instance seeded with a copy
  of the parent's files. Children spawn with argument lists only
  (`shell=False` everywhere), `stdin=DEVNULL`, explicit wall-clock timeouts,
  and captured stdout/stderr. Environment: exactly `PATH` and (Windows)
  `SYSTEMROOT` pass through, `HOME` forced to the sandbox tempdir,
  `LANG=C.UTF-8`; everything else dropped, then `strip_secret_env` runs as
  defense in depth. Python children run as `sys.executable -I`. Timeout
  kills the WHOLE process tree (POSIX: `start_new_session=True` +
  `os.killpg` SIGKILL; Windows fallback `proc.kill()` only — documented
  limitation). No host Docker socket mounts.
- `backend="e2b"|"modal"`: lazy adapters guarded by
  `require_sandbox_extra` (`find_spec`, no import). Requesting a remote
  backend WITHOUT the `[sandbox]` extra fails fast with
  `CRUCIBLE_SANDBOX_NOT_INSTALLED` (exit 6, remediation names
  `SANDBOX_EXTRA_INSTALL_COMMAND`) BEFORE any network activity. Remote
  providers expose a command-string API, so adapters join argv with
  `shlex.join`; the argument-lists-only rule governs LOCAL spawning. An
  injected client means the SDK is never looked up. Unknown backends raise
  `CRUCIBLE_TRIAL_INVALID` (exit 2).
- The replicate clean room is always a fresh LOCAL sandbox; `backend`
  applies to exec-script and bfts preliminary.

Trial stdout/stderr is hostile data: raw on disk (storage-layer semantics),
wrapped via `security.wrap_untrusted` (`<!-- UNTRUSTED_EXTERNAL_CONTENT
BEGIN -->` / `END -->` markers) in every returned preview.

## Error codes (trial-relevant)

| Code | Exit | Meaning |
| :-- | :-- | :-- |
| `CRUCIBLE_TRIAL_INVALID` | 2 | Bad trial input, out-of-order stage transition, bound violation, unknown backend |
| `CRUCIBLE_EVAL_INVALID` | 2 | Hake-gain undefined edge, malformed/mismatched result files |
| `CRUCIBLE_SANDBOX_TIMEOUT` | 3 | Sandboxed child exceeded its wall-clock timeout (tree killed) |
| `CRUCIBLE_REPRODUCTION_FAILED` | 3 | Clean-room reproduce.sh failed (read the classification) |
| `CRUCIBLE_CONFLICT` | 4 | Promotion gate or citation audit failed closed |
| `CRUCIBLE_SANDBOX_NOT_INSTALLED` | 6 | `[sandbox]` extra missing for e2b/modal |
| `CRUCIBLE_PATH_UNSAFE` | 2 | Path escaped the session root |

Domain errors print `error [CODE]` plus a `remediation:` line to stderr,
never a traceback.
