# ViTools build status

Last updated: 2026-12-30 (Round 4 multimodal loop on branch `feat/round4-multimodal-loop` stacked on `ccbeed1`/origin/feat/crucible: R4-M0 root + package-level env-scrubbing conftest.py files + `vt_helpers.py` extraction for package-CWD isolation; R4-M1 yt-md transcript quality gate + .timeline.json sidecar + optional keyframes/OCR seams; R4-M2 visceral resolve-critique CLI/MCP + crucible handoff.json ingestion; R4-M3 crucible ingest-repo mode with rg seam; full verification green: 1781 tests, validate/ruff/mypy/sync all clean. See docs/evidence/r4-verification-2026-12-29.md. Prior: 2026-12-28 Reconciliation R2 crucible metadata cleanup + ToolAnnotations site-export extraction + artifact bundle fix on branch `recon/r2-metadata-annotations`; reconciliation merge of `feat/yt-md-proxy-rrt` round 3 (24 commits: sticky Webshare proxy, resumable batch, RRT index, [sheets] sync, extras schema) into `feat/crucible`; Reconciliation R1b canonical Vidoxlabs repository-URL alignment + yt-md guide round-3 coverage on branch `recon/r1b-url-guide`; Part A2 visceral Option 3 site presence on branch `feat/site-export-b`; Part A1 public site-export readiness on branch `feat/site-export-a`; Crucible M6 Option 3 visuals + site guide + full DoD evidence on branch `crucible/m6`; M5b stale-docstring audit + explicit-init-only session creation on `crucible/m5b`; M5 full CLI + real session/claim MCP tools + four canonical skills on `crucible/m5`; M4 sandboxed trial runner + otel tracing + Hake-gain evaluator on `crucible/m4`; M3 A-RAG corpus + [vectors] guard on `crucible/m3`; M2 retrieval/enrichment on `crucible/m2`; M1 foundation on `crucible/m1`; Visceral WO-V3c CI green on draft PR #6; Round 2 M6 status below unchanged)
Current branch: `feat/round4-multimodal-loop` (R4 work on top of `ccbeed1`; NOT pushed — orchestrator integrates)
Repository: https://github.com/Vidoxlabs/vitools (private)

## Round 4 (branch `feat/round4-multimodal-loop`, 2026-12-29)

R4 lands the multimodal discovery-to-swarm pipeline across three packages with zero cross-package imports (JSON/Markdown file contracts only):

- **R4-M0** — Root-level `conftest.py` plus per-package `conftest.py` files (`packages/vitools-core/tests/conftest.py`, `packages/{crucible,visceral,yt-md}/conftest.py`) scrub all ambient harness/operator env vars (6 harness markers, VISCERAL_ROOT, CRUCIBLE_ROOT, CRUCIBLE_SEARXNG_URL, YT_MD_*, 12 secret API keys) via autouse fixtures so offline tests stay hermetic from both repo root and package CWD. Shared `vitools-core` test helpers live in `packages/vitools-core/tests/vt_helpers.py` (`from vt_helpers import ...`) so per-package `conftest.py` files cause zero module-name collisions during root-anchored collection. Fixes the environment-leak defect where `OPENCODE=1 CLAUDECODE=1` broke harness-detection tests.
- **R4-M1** — yt-md transcript structural quality gate (`quality.py`: N-gram repetition loops, coverage dropouts, lexical density → pass/warning/fail), `YT_TRANSCRIPT_QUALITY_FAILED` error (exit 7), `--allow-low-quality` flag, `.timeline.json` sidecar (default on, crucible-compatible chapter schema), optional keyframes/OCR behind injectable Protocol seams (ffmpeg/tesseract, pure-Python dhash, secret redactor). Test count: 419→505.
- **R4-M2** — visceral `resolve-critique` CLI subcommand + `resolve_critique_ids`/`handoff_path`/`resolution_note` MCP params on `visceral_plan` (still 8 tools); `handoff.py` ingests crucible's `handoff.json` (schema 1.0, fail-closed path validation); `--from-handoff` CLI flag with provenance in `runs.meta_json`; `VISCERAL_INVALID_HANDOFF` error. Test count: 333→365.
- **R4-M3** — crucible `ingest-repo` enrich mode: `ingest_repo_file()` with path safety (blocked folders, symlink escape, binary/oversized rejection), line-anchored `#L<n>:` corpus text, `modality="repo"` source registration, FTS5 indexing; directory ingestion via `RgRunner` Protocol seam + pure-Python fallback (25-file cap); `rg` in vitool.toml + doctor probe. Test count: 535→574.

Full verification: 1781 tests passed (with and without ambient env vars), validate/ruff/format/mypy/sync all clean, site export deterministic, release dry-runs pass for all three tools. Evidence: `docs/evidence/r4-verification-2026-12-29.md`. NOT pushed (orchestrator integrates). Studio batch (Chase the Bag) was active during verification — all ViTools tests are offline, no contention.

### R4 known issues
1. Commit `5e7945a` message says "subagent code" but touches vitools-core test files (ruff import reordering) — message inaccurate, changes benign.
2. Commit `ae73c03` is a historical no-op (file reverted in `97a8ce8`).
3. R4-M4 remaining: skills/guides docs, 3-tool contract test, push + draft PR + CI.



## Crucible tool (M1 foundation, branch `crucible/m1`)

`packages/crucible` — **Crucible**: a zero-daemon deep-research blackboard,
multi-provider evidence retrieval/citation engine, local A-RAG corpus, and
sandboxed technique trial runner. M1 lands the foundation: fail-closed path
containment (NFKC+casefold blocked folders), the untrusted-external-content
boundary markers, the visceral-hardened WAL sqlite3 contract reimplemented
standalone (9 tables incl. the claim ledger, FIFO gaps, read_chunks Context
Tracker, trials, and RE-TRAC `compressions`), atomic claim logging with the
deterministic Psi conflict scorer, the read-only citation audit, the visceral
handoff manifest writer, a real offline NON-MUTATING doctor, and CI-green
CLI/MCP stubs (8 tools exactly; 7 milestone-gated bodies raise
CRUCIBLE_NOT_IMPLEMENTED exit 3 until M2-M4). Four placeholder skills
(`crucible`, `crucible-orchestrator`, `crucible-worker`, `crucible-trial`;
M5 authors real content). CI wiring (mypy override + ci.yml mypy/pytest
steps) landed in M1 ahead of the M5 plan so per-milestone CI covers crucible.
Test count: **146** crucible tests. Measured install sizes (du -sk deltas in
fresh uv venvs, macOS arm64): base 29.4 MiB, +vectors 462.9 MiB, +sandbox
22.7 MiB, +otel 7.4 MiB. Local gate green; NOT pushed (orchestrator
integrates and pushes `feat/crucible`). See docs/decisions.md
"2026-12-28 (Crucible M1)" for every decision + reverse path.

### Crucible M2 (branch `crucible/m2`, 2026-12-28)

M2 lands bounded multi-provider retrieval + enrichment: `crucible/search.py`
(parallel/exa/brave/searxng over injectable httpx transports, 8,192-token
per-query budget, exact + token-Jaccard>=0.8 duplicate blocking persisted
in the new `search_queries` table, deterministic composite pre-crawl
scoring + distinct-hostname top-k selection, SERP payloads at deterministic
`corpus/serp/` paths, disk-pointer-only returns), `crucible/fetch.py`
(three-stage waterfall Jina Reader -> Firecrawl v2 when configured ->
stdlib local HTML-to-text, structured failure classification with per-tier
`fetch_attempts` audit rows, `wrap_untrusted` output at
`corpus/fetched/<source_id>.md`, `CorpusIndexer` seam for M3),
`crucible/enrich.py` (OpenAlex + Semantic Scholar snowballing with bounded
rounds and per-round transactions, REAL yt-md note ingestion with body-hash
verification + optional timeline sidecar, `youtube_locator` second-accurate
locators), `crucible/sources.py` (shared deterministic source registry +
domain classification), schema v2 (`search_queries`, `fetch_attempts`),
six new error codes, the three MCP tools wired real (compact pydantic
models, outputs = pointers + ids; session/corpus/claim/trial and all CLI
subcommands stay stubs until M3-M5; tools auto-provision sessions), and
the doctor `provider_credentials` boolean-presence check. Test count:
**257** crucible tests (111 new), all HTTP over `httpx.MockTransport`
fakes with a socket-layer booby trap + negative control proving zero real
network I/O, plus hostile-fixture tests (forged boundary markers, CAPTCHA
classification, markdown injection). Local gate green; NOT pushed
(orchestrator integrates and pushes `feat/crucible`). See docs/decisions.md
"2026-12-28 (Crucible M2)" for every decision + reverse path.

**CI status (orchestrator, 2026-12-28):** pushed as `ffb3bce`. The run
(52221768856) and two reruns failed with ALL jobs never starting a single
step (zero steps, no logs) while the workflow file was byte-identical to
M1's green run 34 minutes earlier — an account-level GitHub Actions block
(likely private-repo Actions minutes quota; Dependabot runs have also been
queued on `main` for 24h+). Owner decision: continue local milestones and
retry CI at each push. **M2 = local gate green; CI PENDING (account-level
Actions block).** Local evidence: 1097 combined tests (257 crucible), ruff /
mypy strict (65 files CI-shape) / validate 0-0 / check all gates / smoke
crucible PASS / release dry-run verify-install PASS.

### Crucible M3 (branch `crucible/m3`, 2026-12-28)

M3 lands the local A-RAG three-granularity corpus + the optional `[vectors]`
extra guard: `crucible/corpus.py` (deterministic sentence-aligned chunker
into ~1,000-token parents over the M2 token definition — 999/1000/1001
boundary-tested, crossing sentences move whole, over-long sentences
hard-split at token boundaries; FTS5 BM25 `keyword_search` over the new
external-content `corpus_chunks_fts` table with `unicode61 tokenchars '_'`
so `foo_bar()` matches exactly, case-folded, negated-bm25 ranking;
deterministic pure-stdlib TF-IDF `semantic_search` fallback — hand-computed
cosine test, sentence clues grouped by parent chunk — behind the
`VectorIndex` Protocol seam with a lazy lancedb+fastembed backend used only
when `backend="lancedb"` is explicitly requested AND installed;
`chunk_read` with the per-agent `read_chunks` Context Tracker — re-reads
return `already_read=true` and never double-count tokens, race-safe via
`INSERT OR IGNORE`, 8-thread race test), schema v3 (`corpus_chunks` + FTS5
virtual table + sync triggers + `read_chunks.token_count`, idempotent
v2->v3 migration with rows preserved), the `[vectors]` guard
(`CRUCIBLE_VECTORS_NOT_INSTALLED` exit 6 firing BEFORE any indexing work,
remediation naming the exact `uvx --from "vitools-crucible[vectors] @
git+...@crucible-v0.1.0#subdirectory=packages/crucible" crucible-mcp`
command, kept in sync with vitool.toml by a test mirroring yt-md's asr
one), `SqliteCorpusIndexer` plugged into the fetch waterfall (MCP
`crucible_fetch` chunks + indexes by default; no-op remains the Python
default), and the `crucible_corpus` MCP tool wired real (index /
keyword_search / semantic_search / chunk_read; outputs = ids + scores +
pointers, bulk text only via chunk_read, always wrap_untrusted-wrapped
exactly once; CLI subcommands stay stubs until M5). Test count: **338**
crucible tests (81 new), all offline (socket booby-trap covers every corpus
operation; the lancedb path is tested ONLY through Protocol fakes — no
model downloads), plus hostile fixtures (chunk text stored raw, output
wrapped exactly once) and a fresh-venv guard proof (base-only install ->
find_spec("lancedb") None -> exit 6 + exact remediation; positive control
proves keyword + TF-IDF work in the same venv). Local gate green; NOT
pushed (orchestrator integrates and pushes). See docs/decisions.md
"2026-12-28 (Crucible M3...)" for every decision + reverse path.

**CI status (orchestrator, appended after push):** PENDING — GitHub Actions
remains account-blocked (see M2 note); the orchestrator pushes this
milestone and retries CI.

### Crucible M4 (branch `crucible/m4`, 2026-12-28)

M4 lands the sandboxed trial runner + otel tracing + the Hake-gain
evaluator: `crucible/sandbox.py` (the `SandboxBackend` Protocol seam; the
zero-dep `LocalCleanEnvSandbox` — disposable tempdir per instance,
argument-lists-only spawning, `stdin=DEVNULL`, minimal env allowlist
(PATH/SYSTEMROOT pass-through, HOME=sandbox tempdir, LANG=C.UTF-8) plus
`strip_secret_env` defense-in-depth, `sys.executable -I` Python children,
POSIX process-group kill on timeout with a documented Windows
`proc.kill()` fallback, `fork()` seeding for BFTS branching; lazy
E2B/Modal adapters behind the `[sandbox]` extra whose guard fires
`CRUCIBLE_SANDBOX_NOT_INSTALLED` exit 6 BEFORE any network, remediation
naming the exact `uvx --from "vitools-crucible[sandbox] @ git+...`
command kept in sync with vitool.toml by a test); `crucible/trial.py`
(the three techniques over schema-v4 `trials`/`trial_nodes`/
`trial_events` + atomic artifact dirs under `trials/<run_id>/`:
**exec-script** fans an untrusted script out per item with
runner-authored statuses, per-item timeouts (grandchild-kill proven),
secret-env stripping and stdin-closed proofs, wrap_untrusted previews;
**replicate** is the PaperCoder 3-stage validated state machine
(plan.json + config.yaml -> specs/*.md + specs.json -> clean-room
reproduce.sh in a FRESH tempdir with only the declared files) with
deterministic failure classification (author_ambiguity_or_missing_data
vs extraction_or_build_error, fixed precedence, Rule A first);
**bfts** is the 4-stage best-first tree search with enforced
num_drafts/max_debug_depth/debug_prob/max_steps bounds over an
injectable RNG seam (never global random), sandbox fork() per root
draft, and the ablation causal delta); `crucible/otel.py` (always-on
typed spans — tool_call/reasoning/state_transition/memory_op — as JSON
lines to traces.jsonl with tr-/sp- + 16-hex injectable ids and
parent-child linkage; the `OtelSink` Protocol seam; lazy OTLP exporter
behind find_spec with endpoint/headers presence-only; requested-but-
unserviceable OTLP is warn-and-continue on stderr + jsonl-only, never
exit 6); `crucible/eval.py` (**hake-gain**: `g =
(pass_with-pass_without)/(1-pass_without)` with the pass_without=1.0
undefined edge failing closed; promotion requires g > 0 AND zero
regressions, boundary-tested; **fact-check**: offline claim-citation
STRUCTURE validator — orphan citations, locator mismatches,
per-modality locator well-formedness incl. youtube `?t=`, stance labels —
no LLM, no network); schema v4 (`trial_nodes` + `trial_events`,
idempotent v3->v4 migration with rows preserved); and the
`crucible_trial` MCP tool wired real (exec-script/replicate/bfts/status;
stage inputs are caller-scripted JSON mapped onto the new public
`StaticReplicatePolicy`/`QueueBFTSPolicy` adapters — no LLM inside the
tool; `crucible_session`/`crucible_claim` remain M5 stubs). Test count:
**432** crucible tests (94 new), all offline (socket booby-traps cover
the sandbox, tracer, and evaluator; E2B/Modal/OTLP only through
Protocol-seam fakes), plus a fresh-venv sandbox-guard proof (base-only
install -> find_spec("e2b")/("modal") None -> exit 6 + exact
remediation; positive control: local backend exit 0 in the same venv).
Local gate green (1272 combined tests; concurrency suites 10x green;
new timing-sensitive suites 5x stable); NOT pushed (orchestrator
integrates and pushes). See docs/decisions.md "2026-12-28 (Crucible
M4...)" for every decision + reverse path.

**CI status (orchestrator, appended after push):** PENDING — GitHub Actions
remains account-blocked (see M2 note); the orchestrator pushes this
milestone and retries CI.

### Crucible M5 (branch `crucible/m5`, 2026-12-28)

M5 replaces every CLI stub with the full lazy-importing surface: `doctor`;
`state`/`session` init/status/list/node-add/node-complete/gap-push/gap-pop/
compress/ingest-yt/handoff-visceral; search/fetch/enrich; corpus
index/keyword/semantic/read; claim add/adjudicate/verify-report; trial
exec-script/replicate/bfts/status; and eval hake-gain/fact-check. Stdout uses
a deterministic `{tool, version, command, ok, result}` JSON envelope by
default, `--format markdown` is explicit, and domain failures map to
`ERROR_EXIT_CODES` without tracebacks. The CLI maps failed clean-room
reproduction and exec-script timeouts to their reserved exit-3 errors while
MCP keeps M4's structured trial results.

New `crucible/state.py` shares session/DAG/FIFO/RE-TRAC/Psi operations between
the CLI and MCP. `crucible_session` and `crucible_claim` are now real, so all
eight MCP tools have compact annotated models and live stdio coverage; every
input/output schema is strictly below 16,384 bytes (largest: session output
4,503 bytes). Handoff requires an initialized session, session timestamps are
preserved, and an unhealthy doctor emits `ok: false` with exit 5.

The four canonical skills now include their required references and
`agents/openai.yaml` files. Bodies measure 1,065..1,092 M2 tokens, all bundles
have zero second-person pronouns, and 13 CI lint tests enforce frontmatter,
trigger/boundary, token/line/byte, reference, and agent-metadata rules. The
mission's nonexistent `crucible-auditor` reference maps to the real
`claim verify-report` and `eval fact-check` audits. `vitools sync` vendored
all 12 skill-bundle files; generated files were never hand-edited.

The required three-extra configs command initially exposed a core parser
limitation. Repeated `--extra` values now accumulate into an ordered,
de-duplicated PEP 508 list with per-name manifest validation; single-extra
behavior is unchanged. `vitools configs --extra crucible:vectors --extra
crucible:sandbox --extra crucible:otel` exits 0 and renders
`vitools-crucible[vectors,sandbox,otel]` in all six direct server entries plus
the Cursor deeplink. CI YAML and root mypy wiring were parse-checked and
already complete, so neither needed an edit.

Test count: **462** crucible tests (30 new), **1,303** combined tests. Local
gate green: lock/sync, ruff check + format (243 files), strict crucible mypy
(20 files), CI-shape mypy (71 files), sync twice with zero second-pass drift,
validate 0-0, `vitools check` all gates, crucible smoke (8 tools), configs
evidence, and release dry-run with clean-venv wheel + MCP handshake proof.
Concurrency suites passed 10/10 runs (14 tests each). Manual offline CLI
captures are in `/tmp/crucible-m5-manual/`; no checkout `.crucible/` was
created. NOT pushed (orchestrator integrates and pushes). See
`docs/decisions.md` "2026-12-28 (Crucible M5...)" for decisions + reverse
paths.

**CI status (orchestrator, appended after push):** PENDING — GitHub Actions
remains account-blocked (see M2 note); the orchestrator pushes this
milestone and retries CI.

### Crucible M5b (branch `crucible/m5b`, 2026-12-28)

M5b fixes the two quality findings flagged by the M5 session. Finding 1
(stale pre-M5 docstrings/remediations): every docstring and remediation
string in `packages/crucible/src/crucible/` was audited against the
implemented behavior; the `CRUCIBLE_NOT_IMPLEMENTED` remediation (M1
milestone-gate wording vs the real sandbox-client fork/write_file raise
site), the `CRUCIBLE_EVAL_INVALID` remediation ("disjoint-case" vs the
implemented exact case-id pairing), milestone-era module docstrings
(errors.py, fetch.py NoOpCorpusIndexer, trial.py LLM-policy line,
handoff.py/claims.py "wiring comes in M5") were corrected, and a
grep-proof test now asserts every `crucible <word>` remediation reference
names a real command group. All other remediation strings verified
accurate (doctor checks, provider env vars, fetch tiers, Jaccard 0.8,
limit 1..50, install commands pinned to vitool.toml); nothing flagged for
later. Finding 2 (read-only commands auto-provisioned sessions): session
creation is now EXPLICIT-INIT-ONLY — `crucible state init` /
`crucible_session` init / the Python create primitives
(`db.connect_session` + `state.init_session`); every other command requires
an existing session (state.db file AND sessions row) and fails with
`CRUCIBLE_SESSION_INVALID` (exit 2) naming the id, creating ZERO files or
directories (pre-fix a read-only `state status` on an unknown id left 13
files/dirs behind). New `db.connect_existing_session` (with `mode=ro`
opens for pure-read commands) and `sources.require_session` replace the
auto-provisioning paths across CLI, MCP, and module APIs. Skill docs
(core + orchestrator SKILL.md, cli-and-mcp.md reference) updated within
token budgets; `vitools sync` regenerated vendored copies with zero
second-pass drift.

Test count: **495** crucible tests (33 new: 29 in
`test_crucible_m5b_sessions.py` + 4 remediation pins in
`test_crucible_errors.py`; 25 existing expectations updated for the
intentional behavior change, each preserving its intent by initializing
explicitly first — enumerated in docs/decisions.md). Local gate green: lock/sync, ruff check + format,
strict crucible mypy (20 files), CI-shape mypy, combined pytest, sync
twice with zero drift, validate --strict --check-drift, `vitools check`,
crucible smoke, release dry-run. Concurrency suites 10/10. Manual sanity:
read-only command on an unknown session with CRUCIBLE_ROOT=tmp exits 2
with CRUCIBLE_SESSION_INVALID and creates nothing. NOT pushed
(orchestrator integrates and pushes). See docs/decisions.md "2026-12-28
(Crucible M5b...)" for every decision + reverse path.

**CI status (orchestrator, appended after push):** PENDING — GitHub Actions
remains account-blocked (see M2 note); the orchestrator pushes this
milestone and retries CI.

### Crucible M6 (branch `crucible/m6`, 2026-12-28) — FINAL MILESTONE

M6 delivers the complete Definition of Done for crucible: Direction A ·
Option 3 dual-theme SVG visuals, conformed plugin icons, manifest entries,
the site guide with real captured CLI output, and every local DoD gate
green with evidence. No package behavior changes.

**Visuals** (`site/visuals/crucible/`, 4 hand-written SVGs): cover pair
(1280×720; claim cards → blackboard plate → corpus cylinder → trial flask)
and how-it-works pair (1120×340; Blackboard / Retrieve / Reason / Verify
stage cards + 9-chip MCP tool strip). Exact Option 3 tokens, five-bar
stripe on covers (light cover seats it on a `#121214` chip), dual-theme
geometry parity, full standalone SVG accessibility hygiene. **Icons**
(`packages/crucible/assets/`): `logo.png` (512×512 opaque RGBA, 3,283 B)
and `logo-antigravity.png` (512×512 RGBA ~10% transparent margin, 4,246 B)
regenerated with deterministic stdlib-zlib encoder; Nocturne `#10121A`
plate + `#656876` frame + `#7F49EC` crucible-vessel motif + five-bar
stripe; zero metadata chunks. `brand_color` → `#7F49EC`. **Manifest**: 4
new entries (20 total), exact SHA-256/size/dimensions. **Guide**
(`site/guides/crucible.md`): 8 sections, real offline CLI captures
(2026-12-28, tmp `CRUCIBLE_ROOT`), network-dependent commands marked
not-run. **Test**: `test_crucible_visuals.py` (32 tests, TDD — written
before the visuals).

**DEVIATION:** pre-existing site-export blocker — `visceral` shipped in
the M5b base without a guide, blocking `vitools site export` for ALL
tools. Fixed with `[tools.visceral] site = false` opt-out in
`site/export.toml` (commit `58155de`). Orchestrator should author the
visceral guide or confirm the opt-out.

Test count: **527** crucible tests (32 new), **1,368** combined tests.

DoD gate checklist (all LOCAL, 2026-12-28):

| Gate | Result | Evidence |
| :-- | :-- | :-- |
| `vitools sync` ×2 | PASS | 6 written → 0 written (idempotent) |
| `validate --strict --check-drift` | PASS | 0 errors, 0 warnings |
| `smoke crucible` | PASS | CLI + MCP handshake, 8 tools |
| `vitools check` (7 gates) | PASS | all gates green, exit 0 |
| `vitools clients` | PASS | claude-code/codex/opencode pass; mistral-vibe not verified (sign-in) |
| `configs --extra` ×3 | PASS | exit 0; 6 entries + cursor deeplink render `[vectors,sandbox,otel]` |
| Double site export | PASS | exit 0 ×2, zero diff, empty `files/`, 25 files |
| `release.py --dry-run --verify-install` | PASS | all 3 tools: wheel+SBOM+clean-venv+MCP handshake |
| `uv lock --check` + `uv sync` | PASS | 139 packages resolved |
| `ruff check` + `ruff format --check` | PASS | 246 files |
| `mypy --strict` crucible | PASS | 20 files |
| CI-shape mypy (4 pkgs + scripts) | PASS | 71 files |
| Combined pytest | PASS | 1,368 passed |
| Concurrency suites 10× | PASS | 4 suites × 10/10 |
| Base install size | PASS | **29.3 MiB** fresh venv (target ~65 MiB; M1 was 29.4) |

**CI status (orchestrator, final):** PENDING — GitHub Actions remains
account-blocked (see M2 note). Push runs `52239939122` and PR run
`52240138007` on head `1cd3ac5` both failed pre-runner (every job
steps=0, 3–8 s, no logs); a rerun of the M3 run also failed identically
(attempt=2). All gates above are LOCAL evidence only; the block is
account-level (likely private-repo Actions minutes quota) — owner action:
check Settings → Billing → Actions usage.

**Integration state (orchestrator, 2026-12-28):** milestone branches
merged ff-only into `feat/crucible` @ `1cd3ac5`, pushed; **draft PR #7**
(`feat/crucible` → `main`, MERGEABLE, no review comments yet):
https://github.com/Vidoxlabs/vitools/pull/7. `vitools clients` re-run on
the integrated head: **exit 0** — claude-code 2.1.358 pass (4 plugins,
3 MCP servers, 12 skills), codex 0.180.0 pass, opencode 1.19.6 pass
(3 servers connected), mistral-vibe 3.2.9 not verified (config VALID per
`vibe config schema`; plugin loading needs sign-in — consistent with
prior rounds). M6 worktree + `crucible/m6` branch cleaned up. See
docs/decisions.md "2026-12-28 (Crucible M6...)" for every decision +
reverse path.

## Visceral tool (WO-V0..WO-V3c, branch `feat/visceral` — draft PR #6)

`packages/visceral` — **Visceral**: a zero-daemon multi-harness subagent swarm
orchestrator with sqlite3 coordination. It coordinates fleets of harness
subagents through a shared stdlib sqlite3 state database under `.visceral/`,
with file-pattern leases, wave plans, checkpoints, verification, and learnings
— no daemon, no network service. Ships a `visceral` CLI and a `visceral-mcp`
stdio MCP server (8 tools: `visceral_doctor`, `visceral_run`, `visceral_recon`,
`visceral_plan`, `visceral_claim`, `visceral_checkpoint`, `visceral_verify`,
`visceral_learn`) plus two skills (`visceral`, `visceral-verify`).
Test count: **291** visceral tests (840 workspace-wide = 320 vitools-core +
229 yt-md + 291 visceral).

**CI status (2026-12-28):** the round began LOCAL-ONLY per owner decision,
then was pushed for verification as draft PR #6
(https://github.com/Vioxniv/vitools/pull/6). First runs (52207296567,
52207278817 on `01e9a1c`) failed `verify (windows-latest)` only — racing
first-connects ran `os.replace` onto the same auto-written `.gitignore`,
which Windows denies with PermissionError; fixed test-first in `9411193`
(exclusive create + bounded replace retry, 4 denial-simulating regression
tests). Re-runs on `9411193` (52208495502 push + 52208489398 pull_request):
**all 7 jobs success on all 3 OSes** (verify x3, release dry-run x3 covering
BOTH tool manifests, clients). WO-V3b head `67af718` pushed after fixing 4
automated-review findings (all verified real). CI record: first runs
52207296567/52207278817 (`01e9a1c`) failed windows-latest only (fixed in
`9411193`); green runs 52208495502/52208489398 (`9411193`),
52210901822/52210896802 (`0bf8568`, WO-V3b), 52212805345/52212800992
(`7659012`, WO-V3c) — all 7 jobs success on all 3 OSes each.

| Milestone | Commits | State | Notes |
| :-- | :-- | :-- | :-- |
| WO-V0 scaffold + state store | `92c17ae`..`3d2235c` + integration fix `f0a8425` | local gate green; **CI not run (local-only)** | scaffold via `vitools new`; `paths.py` (coordination-root resolution + pattern validation); `db.py`+`leases.py` (sqlite3 state store, pattern leases, FTS5); failing-first tests. Fix `f0a8425`: busy_timeout before WAL switch + bounded connect retry (fresh-connect race flake) |
| WO-V1a planning + learning | `ad239bf`..`18c8f67` + rename fix `4e71363` | local gate green; **CI not run (local-only)** | failing-first tests; `errors.py` taxonomy + `triage.py` Complexity Score; state schema v2 (in-place v1->v2 migration); `planner.py` (wave planning, deferral, blocker gate); `learning.py` (record/recall/inversion/decay/export). Fix `4e71363`: rename `test_errors.py`->`test_visceral_errors.py` (pytest basename collision with yt-md) |
| WO-V1b app layer + MCP server | `754ea45`..`8ca2a9e` | local gate green; **CI not run (local-only)** | error-taxonomy extension; `bootstrap.py` (init-agents materializer, six harness schemas); `doctor.py` (offline env checks); `orchestrator.py` (4-stage coordinator, injectable seams); `cli.py` (lazy-import); `mcp_server.py` (8-tool stdio server); honor `VISCERAL_ROOT` (`37083ca`) |
| WO-V2 skills | `d31b225`..`a216547` | local gate green; **CI not run (local-only)** | author `visceral` tool-usage skill + `visceral-verify` skill; decisions; `sync` re-vendors generated copies |
| WO-V2b correctness fixes | `42669c8`..`c60fe53` | local gate green; **CI not run (local-only)** | blocker remediation references `planner.resolve_critique` (was nonexistent `visceral resolve`); failed verification now counts as failure in `learn` outcomes; skills docs updated |
| WO-V3 final monorepo wiring | `d296390`..`6d5479b` + docs commit | local gate green; **CI not run (local-only)** | mypy strict override + ci.yml mypy/pytest steps for visceral; no-arg release dry-run now rehearses EVERY tool manifest (per-tool out-dirs); full gate green (817 tests), `vitools check` 7/7, concurrency suites 10x green; release dry-run evidence for both tools |
| CI fix: Windows replace-denial | `9411193` | **CI green** (runs 52208495502 + 52208489398, all 7 jobs, 3 OSes) | exclusive-create `.gitignore` (`open "x"` + content verify) + bounded `os.replace` retry in `write_file_atomic`; 4 regression tests simulate the Windows denial deterministically on every OS |
| WO-V3b automated-review findings (4, all verified real) | `7b7e01a`..`67af718` | local gate green (838 tests); **CI green** (runs 52210901822 + 52210896802, all 7 jobs) | self-overlap claim exclusion in `_find_conflicts` (same run/task/holder); re-plan deletes the run's leases+verifications (events kept); `.visceral` added to BLOCKED_FOLDER_NAMES (literal + drift-guard test, lazy-import safe); `_ensure_gitignore` returns on FileExistsError (operator edits respected, no stall/overwrite); skill docs updated + re-vendored |
| WO-V3c automated-review finding 5 (verified real) | `e39e962`..`075ce64` + docs commit `7659012` | local gate green (840 tests); **CI green** (runs 52212805345 + 52212800992, all 7 jobs) | claim is now ONE atomic `BEGIN IMMEDIATE` transaction (all pattern leases + pending->claimed update + event) via new `leases.acquire_lease_in_transaction` helper — a concurrent re-plan can no longer tear claim into claimed-without-leases (torn state reproduced by a deterministic interleaving test before the fix); rollback is the compensation; same-hazard search of run/checkpoint/verify/learn/recon/plan found no other instance (documented in decisions.md); skill docs updated + re-vendored |

Gate evidence (WO-V3 + WO-V3b head `67af718`, 2026-12-28, macOS arm64): `uv lock --check` +
`uv sync --all-packages` exit 0; `ruff check` + `ruff format --check` clean;
`mypy` (CI shape incl. `packages/visceral/src` + scripts) 51 files clean;
combined `pytest packages/vitools-core packages/yt-md packages/visceral` 838
passed; `vitools sync` x2 idempotent (0 written); `validate --strict
--check-drift` 0 errors / 0 warnings; `vitools check` 7/7 (smoke --all 4 passed,
1 skipped); concurrency suites 10/10 green. `vitools smoke visceral` PASS (CLI
+ MCP handshake, 8 tools). Release dry-run (explicit tag) visceral: wheel
`vitools_visceral-0.1.0-py3-none-any.whl` 61,741 bytes, SBOM 182,471 bytes /
30 components, clean-venv `visceral --version` -> `visceral 0.1.0`, `visceral-mcp`
handshake ok (8 tools), digests verified via `shasum -a 256 -c`. No-arg dry-run
now covers BOTH `visceral-v0.1.0` and `yt-md-v0.1.0` (per-tool `dist/<tool>/`
dirs). Refusal spot-check `visceral-v9.9.9` exits 1 (version mismatch). Both
workflow files parse as valid YAML. Full detail in docs/decisions.md
(2026-12-28 Visceral WO-V3 entry).

Gate evidence (WO-V3c head `7659012`, 2026-12-28, macOS arm64; CI green on all 3 OSes): full gate
green — `uv lock --check` + `uv sync --all-packages` exit 0; `ruff check` +
`ruff format --check` clean; `mypy --strict packages/visceral/src` clean;
combined `pytest packages/visceral packages/vitools-core packages/yt-md` 840
passed; `vitools sync` x2 idempotent; `validate --strict --check-drift` 0
errors / 0 warnings; `vitools check` green; both concurrency suites 10/10
green (now including the two WO-V3c claim-vs-re-plan interleaving tests).
Full detail in docs/decisions.md (2026-12-28 Visceral WO-V3c entry).

## Environment (recorded 2026-12-26)

| Tool | Version | Notes |
| :-- | :-- | :-- |
| git | 2.54.0 (Apple Git-157) | |
| uv | 0.14.0 | Installed via Homebrew with owner approval (was missing; build prompt stop condition) |
| python3 | 3.12.16 via `uv python install 3.12` | System python3 is 3.9.6; uv-managed 3.12 used for all work |
| node | v26.15.1 | |
| npx | 11.21.3 | |
| gh | 2.108.0 | Authenticated as Vioxniv, scopes: gist, read:org, repo, workflow |
| ffmpeg | MISSING | Recorded per limit 6; yt-md tests run offline, doctor reports it |
| deno | MISSING | Recorded per limit 6; doctor reports it |

## Round 2 (VITOOLS-02)

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| M1 Review findings | in progress (local gate green; CI pending) | `0eca344` (this STATUS update committed on top) | orchestrator merge + push; CI green on all 3 OSes per the round-2 done-rule |
| M2 [asr] extra | in progress (local gate green; CI pending) | `7bd84dd` (this STATUS update committed on top) | orchestrator merge + push; CI green on all 3 OSes per the round-2 done-rule |
| M3 Real clients | in progress (local gate green; `vitools clients` run green; CI pending) | `cdd440c` (this STATUS update committed on top) | orchestrator merge + push; CI green incl. the new `clients` job per the round-2 done-rule |
| M4 Release rehearsal | in progress (local gate green; CI pending) | `169dec5` (docs committed on top) | orchestrator merge + push; CI green on all 3 OSes incl. the new `release-dry-run` job per the round-2 done-rule |
| M5 Extension proof + live-test decision | in progress (local gate green; CI pending) | `6664f37` (this STATUS update committed on top) | orchestrator merge + push; CI green per the round-2 done-rule |
| M6 Final review + guide + report | in progress (local gate green, 526 tests; CI pending orchestrator merge + push) | `35e294e` + `c9284b0` (report/docs commits on top) | orchestrator merge + push; CI green on all jobs for the M6 head per the round-2 done-rule |

M1 delivered on branch `r2/m1-findings` (separate worktree): fixes for the
three automated review findings on draft PR #1 — A1 (invalid cached notes
are cache misses with warnings, never crashes), A2 (audio download
deadline + socket timeout + bounded retries), A3 (ffmpeg TimeoutExpired →
YT_ASR_FAILED, stdin=DEVNULL) — each with regression tests shown failing
before the fix; the repo-wide pattern search (Task 2: unreferenced
constants, subprocess stdin/timeout hygiene, parsing that escapes as
internal error — fixed with tests or documented with reasons); the
empty-bundle generator fix (Task 3: skill-less bundles ship nothing);
and the VITOOLS-01 CI-history correction (Task 4). Local gate green:
ruff check, ruff format --check, mypy strict on both packages, 393 tests,
`validate --strict --check-drift`, `vitools check` 7/7, `sync` idempotent.
Round-2 done-rule (adopted with the Task-4 correction): a milestone is
done only when its local gate passes AND CI is green on all three OSes
for its pushed commit — M1 stays in progress until the orchestrator's
push is observed green. Candidate scope for M2-M6 (not yet scheduled):
the "Suggested next round" items in docs/reports/VITOOLS-01.md.

M2 delivered on branch `r2/m2-asr` (separate worktree): the `[asr]`
speech extra — `mlx-whisper`/`faster-whisper` moved from the base install
to `[project.optional-dependencies] asr` (base keeps captions, metadata,
doctor, CLI, MCP server, yt-dlp); the `[runtime.extras]` manifest table
(schema + pydantic model + validator tests); `vitools configs --extra
<tool>:<extra>` printing every harness's standalone config with the PEP 508
direct-reference install form (base output byte-identical when no extra is
passed; unknown tool/extra exits 2); the new `YT_ASR_NOT_INSTALLED` error
(exit 6, shared missing-prerequisite class) raised BEFORE any audio download
when captions are unavailable + `max_tier="asr"` + the speech extra is
absent; `yt_doctor` reporting speech as a tri-state (`installed` /
`not_installed` / `unsupported_platform`) with a `fix_command`; docs and
both skills updated. Local gate green: ruff check + format, mypy strict on
both packages (also `--platform win32`), 436 tests, `validate --strict
--check-drift`, `vitools check` 7/7, `sync` idempotent. Measured on macOS
arm64 (2026-12-27): fresh base venv 57 MiB installed / ~18 MB compressed
download; with-extra venv 1144 MiB installed / ~314 MB download (extra adds
~1087 MiB installed); Linux x86_64 resolution dry-run only (base ~19 MB /
[asr] ~134 MB download; installed size not verified, no Docker). Truly-
absent-env proof: fresh venv with the base install (find_spec None for both
speech modules) runs `--version`, `doctor --json` (status not_installed),
and 74 behavioral tests incl. the YT_ASR_NOT_INSTALLED path; the full 436-
test suite passes in the with-extra venv. The uvx direct-reference `[asr]`
form was verified end-to-end against a `git+file://` remote at the final
head commit (`--version` exit 0; doctor reports `installed`), and the base
form reports `not_installed` with the fix command. All measurements,
commands, and judgment calls are in docs/decisions.md (2026-12-27 R2-M2
entry).

The round-1 (VITOOLS-01) milestone table follows below, unchanged.

## Milestones

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| M0 Setup | done | baa63d1 | — |
| M1 Core and validation | done | (see log; docs commit is HEAD) | — (gate green: lock, sync, ruff, mypy strict, 77 tests, validate --strict) |
| M2 Generator and adapters | done | c0e885f (code complete; docs commit is HEAD) | — (gate green: lock, sync, ruff, format, mypy strict, 109 tests, validate --strict --check-drift; sync idempotent; drift negative test passes) |
| M3 Scaffolders, smoke, meta-skills | done | aa2bed5 (code complete; docs commit is HEAD) | — (gate green: lock, sync, ruff, format, mypy strict, 161 tests, validate --strict --check-drift; `vitools check` green; temp-copy scaffold+check gate green with a real mcp 2.4.1 server handshake) |
| M4 yt-md | done | 0a16c7f (code complete; docs commit is HEAD) | — (gate green: lock, sync, ruff, format, mypy strict on both packages, 333 tests total incl. 172 yt-md, validate --strict --check-drift, smoke yt-md real handshake, doctor --json exit 0, wheel + bare-venv --version proof) |
| M5 Integration | done | 10b8f6a | all 7 gate items verified (see docs/reports/VITOOLS-01.md) |
| M6 Review and handoff | done | 802cc06 | strict review + 9 fixes merged; draft PR opened; report in docs/reports/VITOOLS-01.md |

## Plan

1. M0: bootstrap (done in commit baa63d1).
2. M1: done on branch `m1/core` (2026-12-26). Gate green from the repo root:
   `uv lock`, `uv lock --check`, `uv sync --all-packages`, `ruff check`,
   `ruff format --check`, `mypy packages/vitools-core/src` (strict),
   `pytest packages/vitools-core` (77 passed), `vitools validate --strict`.
   Delivered: uv workspace + lockfile, catalog.toml, four JSON schemas,
   vitools-core (manifest/validator/CLI + bundled schema copies), 77-test
   pytest suite, AGENTS.md, CLAUDE.md, docs/security.md, ci.yml (3 OS,
   pinned SHAs), release.yml (per-tool tags, not yet exercised), scripts.
3. M2: done on branch `m2/generator` (2026-12-26). Gate green:
   `uv lock --check`, `uv sync --all-packages`, `ruff check`,
   `ruff format --check`, `mypy packages/vitools-core/src` (strict),
   `pytest packages/vitools-core` (109 passed), `vitools validate --strict
   --check-drift`. `uv run vitools sync` is idempotent (second run writes
   nothing) and the drift negative test (edit one byte -> exit 1 naming the
   file -> restore via sync) passes. Delivered: eight harness adapters +
   shared helpers + registry (`adapters/`), deterministic generator
   (`generator.py`) with conflict rejection, stale-file safety (correction 28),
   drift detection (correction 22), and bundled-schema refresh; `sync`,
   `configs [--local]`, and `validate --check-drift` CLI subcommands; ci.yml
   drift gate; 32-test generator suite with per-harness golden fixtures;
   docs/install.md; committed generated catalog files (empty unit lists until
   M3/M4). See docs/decisions.md (2026-12-26 M2 entry) for every judgment call.
4. M3: done on branch `m3/scaffold` (2026-12-26). Gate green from the repo
   root: `uv lock --check`, `uv sync --all-packages`, `ruff check`,
   `ruff format --check`, `mypy packages/vitools-core/src` (strict),
   `pytest packages/vitools-core` (161 passed), `vitools validate --strict
   --check-drift`, and the aggregate `uv run vitools check` (7/7 gates).
   Delivered: scaffolders `new`/`new-skill`/`new-bundle`/`bump`
   (`scaffold.py`, pure-stdlib PNG writer, in-memory schema validation
   before write, no-overwrite, auto re-sync), smoke tester (`smoke.py`,
   real JSON-RPC stdio handshake: stdout purity, exact tool parity,
   ToolAnnotations, 16 KiB schemas, 44-char names, timeouts + process-group
   kills), the aggregate `check` gate (one pass/fail table), 51 new tests
   (161 total) incl. good/bad MCP fixtures and CLI pass/fail, the
   `vitools-meta` bundle with the three meta-skills (create-vitool,
   sync-adapters, validate-vitool) + generated `plugins/vitools-meta/**`,
   and CI wiring of the aggregate gate. Temp-copy M3 gate green: scaffold
   tool (with CLI+MCP) + bundle + two skills, `uv lock && uv sync
   --all-packages`, `vitools check` -> all gates pass, no hand edits; the
   scaffolded real mcp 2.4.1 server passed the live smoke handshake. One
   spec change: bundle `skills` is now optional (empty bundles valid) —
   see docs/decisions.md (M3 entry) for every judgment call.
5. M4: done on branch `m4/yt-md` (2026-12-26). Gate green from the repo
   root: `uv lock --check`, `uv sync --all-packages`, `ruff check`,
   `ruff format --check`, `mypy packages/vitools-core/src packages/yt-md/src`
   (strict on both), `pytest` (333 passed: 161 vitools-core + 172 yt-md), `vitools validate --strict --check-drift`,
   `vitools smoke yt-md` (real MCP handshake), `yt-md doctor --json` exit 0,
   and the aggregate `uv run vitools check` (7/7 gates). Delivered:
   `packages/yt-md/` (standalone installable package, zero workspace deps:
   vitool.toml, pyproject with PEP 508 markers, README, LICENSE, 512x512 PNG
   logos, 12 src modules, offline test suite with Protocol-seam fakes and a
   live stdio MCP contract test), `skills/yt-md/` (tool-usage) and
   `skills/roblox-video-miner/` (domain-workflow) with references, template,
   and Codex metadata, generated `plugins/yt-md/**` + updated catalogs,
   `skills.sh.json`, `adapters/configs/*`, `docs/catalog.md`, CI mypy/pytest
   steps extended to yt-md, and the root mypy strict override extended to
   `yt_md.*`. Correction-16 measurements (1.1 GB install, ~0.3 s MCP
   handshake, [asr]-extra recommendation) and every judgment call are in
   docs/decisions.md (2026-12-26 M4 entry). The Luau 0.749 claim was NOT
   verified and is omitted from the skill reference.
6. M5 integration, M6 review + draft PR + handoff report.

## Resume instructions for a fresh session

Read `docs/vitools-rfc.md` (full spec) and the VITOOLS-01 build prompt
corrections recorded in `docs/decisions.md`. Run `uv run vitools check`
(the aggregate gate: ruff, format, mypy, pytest, validate --strict, drift,
smoke --all) or the per-milestone gate commands listed in the build prompt.
Never edit generated files (`plugins/**`, marketplace catalogs,
`adapters/configs/**`, `skills.sh.json`, `docs/catalog.md`) by hand; run
`uv run vitools sync` instead (the M3 scaffolders re-run it automatically).
Verify zero drift with `uv run vitools validate --strict --check-drift`.

| R2-M1 Review findings | done | 98eebee | local gate green (394 tests); CI green all 3 OSes: runs 52045688350 + 52045693829 |

| R2-M2 [asr] extra | done | 2a748e6 | local gate green (436 tests, base 57 MiB); CI green: runs 52047719139 + 52047723536 |

| R2-M3 Real clients | in progress | cdd440c | local gate green (484 tests); `vitools clients` exit 0: claude-code 2.1.358 pass, codex 0.180.0 pass, opencode 1.19.6 pass (V2 accepted + local connection), mistral-vibe 3.2.9 not verified (config schema-valid; plugin loading needs sign-in); CI pending (new `clients` job + weekly schedule) |

M3 delivered on branch `r2/m3-clients` (separate worktree): the pinned
real-client check command `vitools clients [--client <id>]` (versions in
repo-root `clients.toml`, the single source of truth; every run in a fresh
temporary home with credential env vars stripped — no sign-in, no API key,
no token); encoded per-client checks verified live on 2026-12-27 against
Claude Code 2.1.358, Codex 0.180.0, OpenCode 1.19.6, and Mistral Vibe 3.2.9;
the generator now emits each plugin's `.claude-plugin/icon.png` (declared
logo copied byte-identical when compliant, deterministic brand tile
otherwise) and the README install line `/plugin install <slug>
--marketplace <owner>/<repo>` — after regeneration the real Claude Code
validator reports no icon warning and no README advice; `docs/manual-checks.md`
(Vibe five-liner + Cursor + Antigravity procedures); a separate CI `clients`
job (ubuntu-latest, network) plus a weekly schedule (fires only once the
workflow is on `main`). Local gate green: ruff check + format, mypy strict
on both packages (also `--platform win32`), 484 tests, `validate --strict
--check-drift`, `vitools check` 7/7, `sync` idempotent, `vitools clients`
exit 0. All findings, judgment calls, and the not-verified list are in
docs/decisions.md (2026-12-27 R2-M3 entry).

| R2-M3 Real client checks | done | 216427d (incl. Windows isolation fix) | local gate green (484 tests); CI green incl. clients job: runs 52050296192 + 52050299877 |

| R2-M4 Release rehearsal | done | 99ca5b8 | local gate green (513 tests, dry-run + refusal + clean-venv handshake evidence); CI green all jobs incl. release-dry-run matrix: runs 52053579264 + 52053583689 |

| R2-M5 Extension proof + live-test decision | in progress | 6664f37 (this STATUS/decisions update committed on top) | local gate green (519 tests); temp-copy newcomer gates all green (tool+skill+dummy-harness); **live speech transcription NOT RUN — ffmpeg absent** (`command -v ffmpeg` exit 1, no output; system installs prohibited; owner permits a model download only if ffmpeg is already installed) |

M4 delivered on branch `r2/m4-release` (separate worktree): the single
tested release script `scripts/release.py` that BOTH the release workflow
and CI call — tag verification against the tool's `vitool.toml`
(`<tool>-v<version>`, distinct refusal messages for malformed tag / unknown
tool / bundle slug / version mismatch, logic shared with the now-importable
`scripts/verify_release_tag.py`), wheel build (`uv build --wheel`),
CycloneDX 1.5 SBOM export (`uv export --format cyclonedx1.5 --frozen
--output-file` — fixes the round-1 workflow's broken `--output` flag),
SHA-256 digests computed in Python (the old `sha256sum` shell step could
never run on Windows), a `--dry-run` mode (all checks, artifacts only,
never a release or tag; tag derived from the manifest when not passed), and
a `--verify-install` clean-venv proof (built wheel installed with base deps
only outside the workspace, `yt-md --version` exit 0, real `yt-md-mcp`
stdio handshake reusing `vitools_core.smoke`). Real mode creates a DRAFT
GitHub release only (`gh release create --draft --verify-tag`, refuses
without a token); `release.yml` now runs this script on a `*-v*` tag push
with `contents: write` scoped to draft creation — only that workflow may
create releases, and only drafts. CI gained a `release-dry-run` job
(ubuntu/macos-15/windows) that rehearses the script on every push/PR and
uploads the wheel, SBOM, and SHA256SUMS as the `release-dry-run-<os>`
artifact (upload-artifact pinned to `cf430e03`, re-verified via `gh api`
2026-12-27); the verify mypy step now also type-checks the repo scripts.
27 new unit tests (513 total), all with a faked subprocess seam — no test
creates a tag or a release. Local gate green: ruff check + format, mypy
strict on both packages with and without scripts (also `--platform win32`),
513 tests, `validate --strict --check-drift`, `vitools check` 7/7; dry-run
exit 0 with digests verified via `shasum -a 256 -c`; wrong/malformed/
unknown/bundle tags refuse with exit 1 and clear messages; clean-venv proof
exit 0 (`yt-md 0.1.0`, handshake ok). Not verified: the real-mode
`gh release create` path end-to-end (no tag exists; hard limits forbid
creating one) and the CI job on real runners. All judgment calls in
docs/decisions.md (2026-12-27 R2-M4 entry).

M5 delivered on branch `r2/m5-extend` (separate worktree): the round-2
extension proof — all three contributor guides (`docs/adding-a-tool.md`,
`docs/adding-a-skill.md`, `docs/adding-a-harness.md`) followed LITERALLY in
a temporary copy of the worktree (rsync, `.git` excluded because the
worktree's `.git` is a gitdir pointer into the main checkout; no doc step
needs git metadata) — adding a real tool (`probe-notes`, one MCP echo tool +
one CLI echo command), a skill into the existing `vitools-meta` bundle
(`probe-checklist`), and a dummy ninth harness (`dummy-harness`, one marker
standalone file). Measured hand-edited files: tool 5, skill 1, harness 10
(the harness doc's "one module, one registry line, one enum value, golden
fixtures" phrasing does not match reality: the enum value must be added to
THREE schema files, the registry is two line edits, and the golden-fixture
repo in `tests/conftest.py` plus hardcoded-harness tests must be updated —
see docs/decisions.md 2026-12-27 R2-M5 entry). Temp-copy gates all green:
`uv lock`/`uv sync --all-packages`, `vitools sync`,
`validate --strict --check-drift`, `smoke probe-notes` (real MCP handshake,
2 tools match manifest), `vitools check` 7/7 (517 tests in the copy),
`regenerate_golden.py`, `pytest -k generator`, full `pytest`
(287 vitools-core after the 3 measured hardcoded-test fixes), `vitools
configs`. Real-repo fixes committed from the findings: owner-aware
scaffolded skill bodies + honest created/updated CLI report (5 regression
tests), an adapter-signature regression test guarding the verified mypy
gap (mypy --strict does not catch module/protocol signature drift; the
doc's stale protocol block produced an adapter that passed mypy/sync/
validate but crashed `vitools configs` with a TypeError), and doc
corrections to all three guides plus the `adapters/__init__.py` docstring.
**Live speech transcription NOT RUN:** `command -v ffmpeg` printed nothing
and exited 1 on this machine (ffmpeg absent); system installs are
prohibited and the owner permits a tiny model download only if ffmpeg is
already installed, so no workaround was attempted (no ffmpeg install, no
model download). Local gate green: ruff check + format, mypy strict on
both packages (also `--platform win32`), 519 tests,
`validate --strict --check-drift`, `vitools check` 7/7. All counts,
evidence, and judgment calls in docs/decisions.md (2026-12-27 R2-M5
entry).

| R2-M5 Extension proof | done | 74f5905 | local gate green (519 tests); CI green: runs 52055377099 + 52055380752; live speech test NOT RUN (ffmpeg absent) |

| R2-M6 Final review + guide + report | in progress | `35e294e` + `c9284b0` (report/docs commits on top) | local gate green (526 tests = 519 + 7 new); CI pending orchestrator merge + push (last pushed head `11cb7a5` green: runs 52055892514 + 52055897246) |

## Brandkit alignment, guides, and repeatability (branch `feat/brandkit-assets`)

Reconciled onto `origin/main` (`6b48dc8`, keeping PR #3's `YT_IP_BLOCKED` fix
intact) and brought all remaining ViTools assets onto **Direction A · Option 3
(Vioxniv Personal Sister-Kit — Dual-Theme Parity)**:

- **Site export hardening:** excluded gitignored files via `git ls-files -z` in
  `site_export.py` (fixing the PR #2 automated review finding) and added
  `banner` type + optional `theme` field to `site_index.schema.json`.
- **Visuals (`site/visuals/`, 16 assets):** 14 standalone dual-theme SVGs
  (ViTools banner, cover, spot, diagram; `yt-md` cover, spot, diagram) plus 2
  composed `1200×630` dark Nocturne OpenGraph PNG cards, recorded in
  `site/visuals/manifest.json` and documented in `site/STYLE.md`. Superseded
  M1 3D WebP renders removed.
- **Flipped package & bundle PNG icons:** replaced the `#FF0033` red diamonds
  (`packages/yt-md/assets/logo.png`, `logo-antigravity.png` with ~10%
  transparent margin) and `#1A73E8` blue tile
  (`plugins/vitools-meta/.claude-plugin/icon.png` via new
  `bundles/vitools-meta/assets/logo.png`), updated `brand_color = "#7F49EC"` in
  both manifests, added the dual-theme `<picture>` header to
  `packages/yt-md/README.md`, and regenerated `plugins/**` via `uv run vitools
  sync`.
- **Guides (`site/guides/`):** authored `vitools.md` (overview + harness
  support tiers from `docs/reports/VITOOLS-02.md`) and `yt-md.md` (8-section
  guide with real `yt-md doctor --json`, `yt-md metadata`, and live
  `YT_IP_BLOCKED` exit-5 capture from 2026-12-27; no transcript fabricated).
- **Repeatability:** added `docs/adding-tool-visuals.md` (linked from
  `docs/adding-a-tool.md` and `README.md`) and scaffolded `tool-visuals` into
  `vitools-meta` (now 4 skills). Verified in a temp copy (`probe-vis`): 6
  visual/guide files edited by hand, `validate --strict --check-drift` 0
  errors / 0 warnings, `site export` emitted `guides=3 visuals=20
  source_files=0 total_files=25`.

M6 delivered on branch `r2/m6-review` (this worktree): the strict review of
the whole PR #1 diff found TWO new issues, both demonstrated live and fixed
with regression tests shown failing before the fix (commit `35e294e`):
(1) `vitools validate` crashed with raw tracebacks on a malformed
pyproject.toml (`TOMLDecodeError` out of the validator's direct
`tomllib.load` calls) or an unreadable SKILL.md / skill dir
(`PermissionError` out of `discover_skills`) — `run_validation` now guards
every check against OSError (findings, not crashes) with precise point
guards (`_load_pyproject`, the `discover_skills` per-entry guard, the
ownership existence check); (2) manifest-declared read paths (`[[skills]]`
path, logo) were not containment-checked — a resolvable `../outside` claim
passed validate green while sync vendored outside-repo files — new
`manifest.path_stays_inside` now refuses escaping paths in the validator,
the generator's skill vendoring, and the icon logo read (sync fails closed).
All previously fixed findings (round-1 nine + the automated review bot's
five threads: A1/A2/A3, Windows isolation, `.exe` assertions) were confirmed
present in code and tests. Also delivered: `docs/reviewing-pr-1.md` (the ten
files that matter most, in reading order; linked from CONTRIBUTING.md) and
the `docs/reports/VITOOLS-02.md` draft (all numbers verified against the
repo + GitHub API; the plan's six bot findings corrected to the verified
five threads). Local gate green: ruff check + format (125 files), mypy
strict both packages (34 files), 526 tests, `validate --strict
--check-drift` clean, `vitools check` 7/7 — all exit 0. Full evidence in
docs/decisions.md (2026-12-27 R2-M6 entry). Commits are local on
`r2/m6-review`; the orchestrator merges, pushes, and observes CI per the
round-2 done-rule.

## Round 3 M1: yt-md proxy correctness (branch `fp/m1`, worktree `vitools-fp-m1`)

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| R3-M1 proxy correctness (yt-md IP-block fix) | done (local gate green; CI run [52188185443](https://github.com/Vioxniv/vitools/actions/runs/52188185443) all 7 jobs success) | `f0b89a1` (branch head at handoff per `git log`) | none — recorded done per orchestrator |

Delivered on branch `fp/m1` (cut from `feat/yt-md-proxy-rrt` at origin/main
`d1eaf34`, includes merged PR #3): (1) `StickyWebshareProxyConfig` replaces
the stock rotating `WebshareProxyConfig` (hardcoded `-rotate` +
`Connection: close` + same-session `retries_when_blocked=10` — all three
owner claims verified against the installed youtube-transcript-api 1.2.6
source, quoted in docs/decisions.md): strips `-rotate`, appends a per-video
`-{session_id}` sticky suffix, keeps connections alive, disables
library-side retries; the caption provider retries IP blocks with FRESH
sessions, bounded at 3 total attempts, only in webshare_sticky mode.
(2) Stage 1 (`fetch_metadata`) and Stage 3 (`_extract_audio`) now pass
yt-dlp's `proxy` option from the same shared per-video session resolver as
Stage 2 captions (Stage 1 previously leaked the direct IP on every cache
miss); one fresh session is minted per video; yt-dlp 429 / bot-wall errors
map to YT_IP_BLOCKED (exit 5) before the unavailability words. (3) `yt-md
doctor` reports proxy mode + offline syntax validation + a REDACTED
endpoint with zero network I/O by default (proven by a booby-trapped
socket/urllib test); the active connectivity probe is the CLI-only
`--probe-proxy` flag against https://example.com (never exposed over MCP).
Everything proven offline via Protocol seams, seeded session factories, and
recording fakes — zero YouTube calls from the build machine. 67 new
regression tests (612 total vs 545 baseline), each shown failing before its
fix (captures in docs/decisions.md and the M1 report). Commits are local on
`fp/m1`; never pushed. Full evidence: docs/decisions.md 2026-12-27 Round 3
M1 entry.

## Round 3 M2: yt-md resumable batch mode (branch `fp/m2`, worktree `vitools-fp-m2`)

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| R3-M2 resumable batch mode (`yt-md batch`) | done (local gate green; CI run [52190673144](https://github.com/Vioxniv/vitools/actions/runs/52190673144) all 7 jobs success on head `222173d`; the intermediate windows-only failure on `872b838`, run 52190058395, was fixed by `222173d` and is recorded in decisions.md) | `222173d` (branch head per `git log`) | none — recorded done per orchestrator |

Delivered on branch `fp/m2` (cut from `feat/yt-md-proxy-rrt` at `f0b89a1`,
includes the completed M1 proxy-correctness work): `yt-md batch <source>` —
CLI-only in M2 (no MCP tool; the MCP contract test still asserts exactly
`yt_transcribe`/`yt_metadata`/`yt_doctor`). (1) Manifests: plain text (one URL
or video ID per line, `#` comments/blank lines ignored), JSON (array of rows or
object with a `videos`-style array), CSV (header with `url`/`video_id`);
optional `ref_id`/`title`/`url`/`video_id`/`date_added` per row (RRT export
shape), unknown extra columns ignored, malformed rows abort with the new
`YT_BATCH_MANIFEST_INVALID` (exit 2) naming the row. (2) State file
`.yt-md-batch-state.json` in the output dir (per-video pending/done+note/
ip_blocked/failed+error, keyed by video ID, atomic mkstemp+`os.replace` writes
after each video); re-running skips done videos whose note still exists and
resumes the rest. (3) Stop on IP block: records `ip_blocked`, stops
immediately, prints the exact resume command + per-IP/temporary reminder,
exits 5; other domain errors record `failed` and processing continues.
(4) Each processed video gets a fresh M1 sticky session (one shared
Transcriber/resolver; M1 mints per transcribe() call); `--delay-seconds`
default 1.0 slept between processed videos only. (5) Exit codes: 0 all
done/skipped, 5 block stop, 2 usage/manifest/state, otherwise the first
failed video's code; progress + summary on stderr. Everything proven offline
(scripted transcriber seam, injected sleep, seeded session factory,
`os.replace` spy) — zero YouTube calls. 37 new tests (649 total vs 612
baseline), each shown failing before its fix. Full evidence: docs/decisions.md
2026-12-27 Round 3 M2 entry. Commits are local on `fp/m2`; never pushed.

## Round 3 M4: yt-md index RRT generator (branch `fp/m4`, worktree `vitools-fp-m4`)

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| R3-M4 Research Reference Table generator (`yt-md index`) | done (local gate green; CI run [52192456051](https://github.com/Vioxniv/vitools/actions/runs/52192456051) all 7 jobs success) | `b87d547` (branch head at handoff per `git log`) | none — recorded done per orchestrator |

Delivered on branch `fp/m4` (cut from `feat/yt-md-proxy-rrt` at `222173d`,
includes the completed M1 proxy-correctness and M2 batch-mode work):
`yt-md index <source>` — CLI-only in M4 (no MCP tool; the MCP contract test
still asserts exactly `yt_transcribe`/`yt_metadata`/`yt_doctor`), FULLY
OFFLINE (booby-trapped socket/urllib test proves zero network I/O). (1) The
manifest uses the SAME formats and the SAME parser as `yt-md batch`
(`batch.load_manifest`: text/JSON/CSV with optional
`ref_id`/`title`/`url`/`video_id`/`date_added`), joined with
`--output-dir`/*.md notes by frontmatter `video_id` (read via
`formatter.split_note`). (2) Rows: every manifest row in manifest order
(duplicates kept), pending rows included; Ref ID from the manifest else
position-based `RRT-001`…; status precedence note-on-disk →
`Transcript Ready`, batch-state `ip_blocked` → `IP Blocked`, else `Pending`;
Date Added: manifest `date_added` → note `extracted_at_utc` → `upload_date`
→ empty. (3) Transcript File Link: local RELATIVE POSIX path from the output
file's directory (cwd on stdout), empty for pending rows. (4) Output: static
HTML (heading + subtitle + five RRT columns, hyperlinked titles, all
untrusted text HTML-escaped, hrefs always the canonical https watch URL),
Markdown (`[title](url)`), or CSV (six plain columns: title and URL split);
`--format` or extension inference, `--output` (atomic write) or stdout
(default HTML); deterministic output (no timestamp). (5) Orphan notes warn
to stderr and are excluded (manifest is the source of truth). (6) Errors:
shared `YT_BATCH_MANIFEST_INVALID` / `YT_OUTPUT_PATH_UNSAFE` (exit 2), clean
messages, never a traceback. 52 new tests (701 total vs 649 baseline), each
shown failing before its fix. Full evidence: docs/decisions.md 2026-12-27
Round 3 M4 entry. Commits are local on `fp/m4`; never pushed.

## Round 3 M5: yt-md sheets sync — Google Sheets/Drive RRT sync (branch `fp/m5`, worktree `vitools-fp-m5`)

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| R3-M5 Google Sheets/Drive RRT sync (`yt-md sheets sync`, `[sheets]` extra) | done (local gate green; CI run [52194784126](https://github.com/Vioxniv/vitools/actions/runs/52194784126) all 7 jobs success) | `dcde6ba` (merged into `feat/yt-md-proxy-rrt`) | none — recorded done per orchestrator |

Delivered on branch `fp/m5` (cut from `feat/yt-md-proxy-rrt` at `b87d547`,
includes the completed M1 proxy-correctness, M2 batch-mode, and M4 index
work): `yt-md sheets sync --manifest <file>` — CLI-only in M5 (no MCP tool),
requires the optional `[sheets]` extra (`google-auth` + `requests` only; no
google-api-python-client/gspread). (1) Computes the RRT rows through the
SHARED M4 join (`index.collect_rrt_rows`, extracted behavior-preservingly —
all 52 M4 tests green). (2) Uploads each `Transcript Ready` note to the
configured Drive folder (v3 multipart upload; existing files reused by name
via `files.list`) and uses the `webViewLink` (or the
`https://drive.google.com/file/d/<id>/view` fallback) for the Transcript
File Link column; pending/IP-blocked rows sync with empty links and their
Status. (3) Writes rows to columns A-E of the first sheet (Sheets v4
`values.get`/`batchUpdate`/`append`, `USER_ENTERED`) with
`=HYPERLINK("<url>","<label>")` formulas preserving cell hyperlinks.
(4) Idempotent on re-run: updates existing rows by Ref ID, appends new rows,
reuses Drive files by name — proven across two runs against a stateful fake
backend. (5) Missing extra → `YT_SHEETS_NOT_INSTALLED` exit 6 BEFORE any
network (find_spec probe); missing config → `YT_SHEETS_CONFIG_INVALID`
exit 2; Google HTTP 403/429/5xx, network, malformed responses →
`YT_SHEETS_SYNC_FAILED` exit 7; messages name exception types only.
(6) Config: `--spreadsheet-id`/`--drive-folder-id`/`--credentials` fall back
to `YT_MD_SHEETS_SPREADSHEET_ID`/`YT_MD_DRIVE_FOLDER_ID`/
`YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON` (arg wins). (7) `[runtime.extras.sheets]`
declared with measured `approximate_installed_size_mb = 2.7` plus the
owner-mandated `permissions.network_outbound = true`, `secrets_optional`,
`env_optional` (schema + ExtraSpec extended, `extra="forbid"` kept).
Measured 2026-12-27 macOS arm64: base fresh venv 58364 KB (57.0 MiB) vs
+[sheets] 61084 KB (59.7 MiB) = 2720 KB ≈ 2.7 MiB installed delta
(google-auth + pyasn1 + pyasn1-modules; requests already transitive);
~0.55 MB download delta (wheel Content-Lengths). Truly-absent-env proof:
fresh base venv — `find_spec("google")` None / `find_spec("google.auth")`
raises ModuleNotFoundError, `yt-md --version` exit 0, `yt-md sheets sync`
exits 6 with the exact uvx remediation despite a nonexistent credentials
path and a dead proxy (probe fires before credentials/network); with-extra
venv runs the full suite green. 29 new sheets tests + schema/configs/
taxonomy tests, each shown failing first. All HTTP through an injectable
transport seam — zero real network in tests. Full evidence: docs/decisions.md
2026-12-27 Round 3 M5 entry. NOT verified (impossible offline): real Google
API behavior, real auth, live sync. Commits are local on `fp/m5`; never
pushed.

## Round 3 M6: integration, final report (orchestrator, branch `feat/yt-md-proxy-rrt`)

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| R3-M6 final docs + report (`docs/reports/VITOOLS-03.md`) | done (local gate green; CI runs [52195459522](https://github.com/Vioxniv/vitools/actions/runs/52195459522) push + [52195477774](https://github.com/Vioxniv/vitools/actions/runs/52195477774) pull_request, all 7 jobs success each) | `7df5bef` (draft PR #5) | none — recorded done per orchestrator; this row-flip commit is docs-only |

Integration facts: all round-3 milestone branches (`fp/m1` `fp/m2` `fp/m4`
`fp/m5`) were merged `--ff-only` into `feat/yt-md-proxy-rrt`, pushed, and
observed green on all 7 CI jobs per milestone (runs 52188185443, 52190673144,
52192456051, 52194784126; the single intermediate failure — run 52190058395
on `872b838`, windows-latest path-quoting assertion — was fixed in `222173d`
and is recorded in decisions.md and docs/reports/VITOOLS-03.md). The
milestone sections above retain their original handoff wording ("commits are
local, never pushed"); this section is the authoritative integration record.
`main` was never pushed to or committed on directly. Final report:
`docs/reports/VITOOLS-03.md`.
## Part A1: public site-export readiness (branch `feat/site-export-a`, 2026-12-28)

Public-release prep part A1 on top of the `feat/crucible` integration head
`7030c0b`; commits are local on `feat/site-export-a` (orchestrator
integrates; nothing pushed, tagged, or merged). Three orchestrator-verified
findings fixed:

- **Finding 1 (public export failed):** `docs/decisions.md` (224,588 bytes)
  exceeded `max_file_bytes` (200,000) in the public allow-list, so
  `vitools site export --visibility public` exited 1. Fixed by excluding
  `docs/decisions.md` in `site/export.toml` (mirrors the `docs/STATUS.md`
  precedent; internal engineering log, not site content), with a repo-config
  regression test and an excluded-oversized-file mechanism test.
- **Finding 2 (guide copy bar):** scrubbed all 23 em-dashes (U+2014) from
  `site/guides/{vitools,yt-md,crucible}.md` with plain punctuation
  (colons, commas, semicolons, parentheses; `None` table cells), preserving
  meaning; zero banned cliches and zero private patterns (verified).
  Enforcement wired into guide loading in `site_export.py`
  (`_check_guide_copy_bar`): export now fails closed on em-dashes and banned
  marketing cliches in any guide, in both visibilities. Tests written first
  and observed red: a fixture plant test (tool + overview guides) and a
  repo-level scan of the real guides (em-dashes, cliches, emails, home
  paths, secret patterns). Two verbatim crucible output quotes had one
  em-dash each normalized to a semicolon, with framing notes saying so; the
  live strings (`packages/crucible/src/crucible/doctor.py`, `errors.py`)
  still contain em-dashes, an optional follow-up so the quotes can be
  restored verbatim.
- **Finding 3 (CI):** added `.github/workflows/site-export.yml` (push to
  `main` on catalog/packages/bundles/skills/site paths + published
  releases): aggregate gate, deterministic double public export with zero
  diff, `vitools-site-bundle` artifact (index.json, guides/, visuals/,
  checksums.json only), and an optional `vitools-site-export`
  repository_dispatch to `Vidoxlabs/vioxniv.com` gated on
  `secrets.VIOXNIV_SITE_DISPATCH_TOKEN != ''` (skipped, never fails, when
  unset). All actions pinned to the same full-length SHAs as `ci.yml`;
  `permissions: contents: read`. One deliberate addition: an explicit
  `uv sync --all-packages` step before `vitools check` (the check runs
  mypy/pytest/smoke over every workspace package; the virtual root env
  alone only carries vitools-core).

Gate evidence on the final commit (local, macOS arm64): `uv lock --check` +
`uv sync --all-packages` exit 0; ruff check + format clean (246 files);
mypy strict clean (23 files vitools-core-only; 71 files with the CI-shape
invocation); **1372 tests passed** (vitools-core + yt-md + visceral +
crucible); `vitools sync` twice, second run 0 written (103 unchanged);
`validate --strict --check-drift` 0 errors / 0 warnings; `vitools check`
7/7 PASS (smoke 6 passed, 1 skipped); **double public export zero-diff**:
156 files per export (guides=3, visuals=20, source_files=131), identical
trees, checksums.json covers all 155 other files, exported guides
em-dash-free; `scripts/release.py --dry-run --verify-install` (no arg)
rehearsed all three tools (crucible, visceral, yt-md) with clean-venv
install + MCP handshake proofs, exit 0 (`dist/` cleaned up). Public export
contents: index.json, checksums.json, guides/ (crucible.md, vitools.md,
yt-md.md; visceral still opted out via `[tools.visceral]`, expected at this
stage), visuals/ (20 files), files/ (131 allow-listed sources;
`docs/decisions.md` and `docs/STATUS.md` absent). NOT VERIFIED: any CI run
(Actions still account-blocked) and the workflow's dispatch step (secret
unset locally). Full decision record with reverse paths: docs/decisions.md
"2026-12-28 (Part A1: public site-export readiness)".

## Part A2: visceral Option 3 site presence (branch `feat/site-export-b`, 2026-12-28)

Public-release prep part A2 on top of the `feat/crucible` integration head
`4d126c6` (which already contains yt-md + visceral + crucible M1-M6 and the
Part A1 commits); commits are local on `feat/site-export-b` (orchestrator
integrates; nothing pushed, tagged, or merged). The `visceral` site-export
opt-out is removed, so `vitools site export --visibility public` now covers
all shipped tools:

- **Four hand-written dual-theme SVGs** under `site/visuals/visceral/`:
  cover pair (1280x720) with the Vioxniv mark, 64px title, two-line tagline,
  five-bar stripe (light variant seated on the `#121214` chip), and a flat
  lease-hub motif (four worker tiles, border spokes, accent coordination
  plate with pattern-lease pills, three-pill wave strip, one surgical accent
  rule); pipeline pair (1120x340) with four 228x166 stage cards using the
  real stage names Recon / Plan / Claim + Run / Verify + Learn (violet top
  rule on Claim + Run), border arrows, and the eight MCP tool chips below.
  Full Option 3 token parity, forced-colors blocks, zero forbidden
  constructs; the diagram pair omits the stripe, matching the
  vitools/yt-md/crucible reference pattern.
- **Manifest**: 4 new entries (20 -> 24) with exact SHA-256/size/dimensions,
  date 2026-12-28, `how_made = "hand-written-svg"`.
- **Guide** `site/guides/visceral.md`: 8 sections with real offline CLI
  captures (doctor, recon, plan, claim, checkpoint, verify, learn, status,
  run, init-agents, plus three real error captures) from a temp git repo on
  2026-12-28; zero em-dashes and zero banned cliches (the
  `VISCERAL_LEASE_CONFLICT` remediation is paraphrased because the verbatim
  line names the stale-lease reaper subcommand, whose name matches the
  banned cliche stem `unlock\w*`; root paths shortened to `<tmp-root>`).
- **Opt-out removed**: the `[tools.visceral]` block and its M6 comment are
  deleted from `site/export.toml`.
- **Icons**: the scaffold placeholder tiles (`#1A73E8`) were replaced with
  Option 3 Nocturne emblems (opaque `#10121A` plate, `#656876` rx=44 frame,
  flat lease-hub motif, mini five-bar stripe; antigravity variant with the
  `#7F49EC` rim over a 50px transparent margin) via an ad-hoc deterministic
  stdlib-zlib encoder (crucible M6 precedent; encoder not committed), and
  `brand_color` aligned `#1A73E8` -> `#7F49EC`; `vitools sync` regenerated
  the 6 affected `plugins/visceral/` files.
- **Tests**: `packages/visceral/tests/test_visceral_visuals.py`, 42 tests
  (geometry parity, accessibility, forced-colors, forbidden constructs,
  tokens, stripe/chip, PNG conformance, manifest integrity, guide
  frontmatter/copy-bar/privacy, export-config opt-out removal), written
  first and observed red (28 failed / 6 passed) before implementation.

Gate evidence on commit `ea51ff9` (local, macOS arm64): `uv lock --check` +
`uv sync --all-packages` exit 0; ruff check clean + format clean (248
files); mypy strict clean (23 files vitools-core-only; 71 files CI-shape);
**1414 tests passed** (vitools-core + yt-md + visceral + crucible, 59.17s);
`vitools sync` twice, both runs 0 written (103 unchanged);
`validate --strict --check-drift` 0 errors / 0 warnings; `vitools check`
7/7 PASS (smoke 6 passed, 1 skipped); **double public export zero-diff**:
161 files per export (guides=4 including visceral.md, visuals=24,
source_files=131), identical trees; index.json lists visceral with
status pre-release, site_excluded=false, guide attached, 4 visuals,
9 extracted error codes, 8 MCP tools; no-arg
`scripts/release.py --dry-run --verify-install` exit 0 rehearsing all three
tools (crucible wheel 129,087 bytes, visceral 64,684 bytes, yt-md 36,860
bytes) with clean-venv install + MCP handshake proofs (`dist/` cleaned).
NOT VERIFIED: any CI run (Actions account-blocked). Full decision record
with reverse paths: docs/decisions.md "2026-12-28 (Part A2: visceral
Option 3 site presence)".

## Part A3: cursor bot LanceDB findings on PR #7 (branch `fix/crucible-lancedb`, 2026-12-28)

Two High-severity cursor[bot] review findings on draft PR #7, both in
`packages/crucible/src/crucible/corpus.py`, verified real and fixed
test-first (branched from integration head `f29f022`; commits `f351e2e`,
`94b1d03`, plus the docs commit):

- **Finding 1 (comment 5071030796, "LanceDB semantic hits always dropped")
  — fixed in `f351e2e`.** `semantic_search`'s lancedb branch kept hits only
  `if score > 0`, but `LanceDbVectorIndex.search` returns negated L2
  distances (always <= 0), so every real `backend="lancedb"` search
  returned zero hits. Fix: keep the index's top-k nearest neighbors as-is
  (only stale sentence ids skipped); the `> 0` filter stays only inside
  `tfidf_scores` (cosine path). `VectorHit.score` remains negated L2 — no
  consumer (`_group_by_chunk`, MCP tool, CLI) assumes positive scores.
- **Finding 2 (comment 5071030801, "Empty LanceDB table cannot be
  created") — fixed in `94b1d03`.** `_table()` called `create_table(name,
  data=[], schema=None)` up front, which real LanceDB rejects (no schema
  inferable from empty data), so the first `sync()` failed. Fix: lazy
  table creation — `sync()` no-ops when there is nothing to add, creates
  the table from the first real batch of rows, and `search()` returns []
  while the table does not exist. `require_vectors_extra()` and lazy
  imports intact.
- **Tests**: +8 crucible tests (1 in `test_crucible_corpus.py`: negated-L2
  fake-`VectorIndex` hits kept + stale-id skip pinned, observed RED
  `assert 0 == 2` pre-fix; 7 in new `test_crucible_lancedb.py`: fake
  lancedb/fastembed modules in `sys.modules` mimicking real semantics, 6
  observed RED `ValueError: Cannot infer schema from empty data` pre-fix,
  incl. an end-to-end `semantic_search(backend="lancedb")` over the real
  `LanceDbVectorIndex`). Crucible total now **535** (was 527); no existing
  test weakened, skipped, or deleted. Hazard search: the only remaining
  `score > 0` filter is the correct one in `tfidf_scores`; the only
  `create_table` is the new lazy one; skill docs describe no lancedb score
  semantics or first-use behavior, so no skill doc changes (sync wrote 0).
- **Gate evidence on committed HEAD** (local, macOS arm64): `uv lock
  --check` + `uv sync --all-packages` exit 0; ruff check + format clean
  (249 files); mypy strict clean (23 files vitools-core-only, 71 files
  CI-shape); combined pytest vitools-core + yt-md + visceral + crucible
  **1422 passed** (was 1414 at Part A2); `vitools sync` twice, both 0
  written (103 unchanged); `validate --strict --check-drift` 0/0;
  `vitools check` all gates PASS (smoke 6 passed, 1 skipped); `vitools
  smoke crucible` PASS; double public export zero-diff (161 files per
  export: guides=4, visuals=24, source_files=131). NOT VERIFIED:
  real-LanceDB/fastembed execution ([vectors] extra not installed; no
  model downloads — fakes mimic the cited real semantics) and any CI run
  (Actions account-blocked). Full record with reverse paths:
  docs/decisions.md "2026-12-28 (Part A3: cursor bot LanceDB findings on
  PR #7)".
