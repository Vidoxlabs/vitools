---
name: crucible-trial
description: >-
  Use when a request mentions "crucible trial", "replicate a paper with reproduce.sh", "run a BFTS search", "PaperCoder clean-room reproduction", or "hake-gain promotion gate". Do not use when a task needs only plain corpus search, claim logging, or session state without a sandboxed technique trial. Runs the sandboxed technique-trial runner: exec-script fan-outs, the PaperCoder three-stage replicate protocol, the four-stage BFTS loop, aspect adjudication, read-only citation binding, and offline Hake-gain evaluation.
license: MIT
compatibility: Requires Python 3.12+ and the vitools-crucible package.
metadata:
  author: Vioxniv
  category: domain-workflow
---

# crucible-trial

## Use when

Use this skill for sandboxed technique trials in a Crucible session:
exec-script fan-outs, PaperCoder clean-room reproduction, BFTS tree search,
and the offline Hake-gain promotion gate. The CLI is `crucible`; the MCP
tool is `crucible_trial` on `crucible-mcp`. Stage inputs are caller-scripted
JSON; no LLM runs inside the tool.

## Do not use when

Do not use this skill for plain corpus search, claim logging, or session
state without a trial run; those belong to the companion crucible skills.
Do not use this skill for live provider calls from tests.

## Techniques and state

Three techniques (exec-script, replicate, bfts) persist state in the
schema-v4 tables (`trials`, `trial_nodes`, `trial_events`); artifacts live
under `.crucible/sessions/<id>/trials/<trial_id>/`. Stage transitions are
validated — out-of-order calls (no skipping) raise `CRUCIBLE_TRIAL_INVALID`
(exit 2); accepted transitions land in `trial_events`.

## PaperCoder replicate protocol

Stage 1 `plan` (`crucible trial replicate --stage plan --plan-json JSON`)
writes `plan.json` (dependency-ordered; every `depends_on` references an
earlier declared file) plus `config.yaml`. Stage 2 `spec` (`--specs-json
JSON`) writes `specs/<file>.md` per declared file plus `specs.json`. Stage 3
`reproduce` (`--materials-json JSON --reproduce-script TEXT`) runs
`reproduce.sh` in a FRESH clean-room sandbox holding ONLY the declared
files plus the script — no stage-1/2 artifacts. The shell comes from
`shutil.which` (`sh` then `bash`); no POSIX shell raises
`CRUCIBLE_TRIAL_INVALID`.

Failure classification is deterministic, Rule A first: output referencing a
config-declared data file, or a missing-file signature for a non-declared
path, classifies as `author_ambiguity_or_missing_data`; Python/shell error
signatures (Traceback, SyntaxError, ImportError, ModuleNotFoundError,
NameError, "command not found") or any other failure classify as
`extraction_or_build_error`. The CLI maps failure to exit 3
(`CRUCIBLE_REPRODUCTION_FAILED`); MCP returns the structured classification.

## BFTS four-stage loop

1. `preliminary`: spawn `num_drafts` root drafts (bound 1..8), each in its
   own sandbox `fork()`.
2. `tuning`: grow debug generations while `debug_depth < max_debug_depth`
   (0..10) AND a strict draw `< debug_prob` (0.0..1.0; equality does NOT
   debug). The RNG seam is injectable (default per-run `random.Random(0)`),
   never global `random`.
3. `agenda`: expand the best node by `metrics["score"]` (ties by node_id)
   up to `max_steps` expansions (1..100), then halt.
4. `ablation`: record the causal delta `delta = with_score - without_score`
   into `result_json`; status -> `completed`.

## Adjudication, citations, and the promotion gate

`crucible claim adjudicate` scores each aspect tag with Psi:
`psi = S_supports - S_refutes` over authority, corroboration, and recency
facets. Labels: `psi >= 0.15` Supported, `psi <= -0.15` Refuted, otherwise
Contested — ties included; Supported/Refuted resolve the conflict row,
Contested keeps it open.

Citation binding is read-only (prose never mutated):
`crucible claim verify-report` audits `[claim:<id>][@<locator>]` resolution;
`crucible eval fact-check` adds locator well-formedness and stance validity.

`crucible eval hake-gain --baseline FILE --candidate FILE` computes the
offline paired gain `g = (pass_with - pass_without) / (1 - pass_without)`.
Promotion requires `g > 0` AND zero regressions; `pass_without == 1.0` is
invalid (undefined gain), as are out-of-range rates and mismatched case ids
— all `CRUCIBLE_EVAL_INVALID` (exit 2).

## Sandbox backends and guards

The default `local` backend is zero-dep: tempdir containment, argument
lists only (`shell=False`), stdin DEVNULL, env allowlist `PATH`/`SYSTEMROOT`
plus forced `HOME`/`LANG=C.UTF-8`, `sys.executable -I` children, and
process-tree kill on timeout. `--backend e2b|modal` without the `[sandbox]`
extra fails fast with `CRUCIBLE_SANDBOX_NOT_INSTALLED` (exit 6) before any
network. Trial output is hostile: raw on disk, `wrap_untrusted`-wrapped in
returned previews.

## Errors

Exit 2: `CRUCIBLE_TRIAL_INVALID`, `CRUCIBLE_EVAL_INVALID`,
`CRUCIBLE_PATH_UNSAFE`. Exit 3: `CRUCIBLE_SANDBOX_TIMEOUT`,
`CRUCIBLE_REPRODUCTION_FAILED`. Exit 4: `CRUCIBLE_CONFLICT`. Exit 6:
`CRUCIBLE_SANDBOX_NOT_INSTALLED`. Errors print `error [CODE]` plus a
`remediation:` line to stderr, never a traceback.

## References

`references/papercoder-bfts-spec.md` carries the full stage contracts,
classification rules, bounds, Psi formula, and sandbox semantics.
