---
title: Crucible
summary: Zero-daemon deep-research blackboard with multi-provider evidence retrieval, a local A-RAG corpus, atomic claim adjudication, and sandboxed technique trials.
status: pre-release
reading_time: 7 min
visuals:
  - crucible/cover-dark.svg
  - crucible/cover-light.svg
  - crucible/how-it-works-dark.svg
  - crucible/how-it-works-light.svg
---

# Crucible

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../visuals/crucible/cover-dark.svg">
  <img src="../visuals/crucible/cover-light.svg" alt="Crucible cover showing evidence claim cards feeding into a central session blackboard plate, a corpus database cylinder, and a sandboxed trial flask connected by a violet rule." width="1280" height="720">
</picture>

## What it does

Crucible coordinates deep-research sessions through a shared stdlib `sqlite3` blackboard under `.crucible/` (no daemon, no required network service). It combines a DAG of research nodes, an atomic claim ledger with deterministic Psi conflict scoring, a local A-RAG corpus (keyword BM25 + optional vector search), and sandboxed technique trials with offline Hake-gain evaluation, exposed through both a full CLI (`crucible`) and eight stdio MCP tools (`crucible-mcp`).

## When to use it, and when not to

**Use Crucible when:**

- You run multi-step deep-research sessions where findings, evidence claims, and open gaps must persist across agent context windows on a shared blackboard.
- You need deterministic claim adjudication (Psi scoring) that fails closed on contested aspects instead of forcing synthetic consensus.
- You want a local A-RAG corpus over fetched sources with BM25 keyword search and optional vector semantic search.
- You need sandboxed technique trials (exec-script fan-out, PaperCoder clean-room reproduction, BFTS tree search) with offline Hake-gain promotion gates.

**Do not use Crucible when:**

- The task is a single self-contained query with no need for persistent session state.
- You need a Visceral file-lease swarm (a different concurrency model) or plain yt-md transcription without research state.
- You need live provider search/fetch/enrich but have not configured any provider credential (all retrieval raises `CRUCIBLE_PROVIDER_NOT_CONFIGURED`, exit 6, until one is set).

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../visuals/crucible/how-it-works-dark.svg">
  <img src="../visuals/crucible/how-it-works-light.svg" alt="Crucible pipeline diagram: Blackboard, Retrieve, Reason, and Verify stages with the eight MCP tool chips below." width="1120" height="340">
</picture>

1. **Blackboard:** `crucible state init` creates the session layout (`.crucible/sessions/<id>/` with `state.db` in WAL mode, `plan.md`, `todo.md`, `checklist.md`, `traces.jsonl`, `findings/`, `corpus/`, `trials/`); DAG nodes, FIFO gaps, and RE-TRAC compressions persist here. Session creation is explicit-init-only: every other command requires an existing session and fails `CRUCIBLE_SESSION_INVALID` (exit 2) for an unknown id, creating nothing.
2. **Retrieve:** `crucible search` runs bounded multi-provider search (Parallel, Exa, Brave, SearxNG), `crucible fetch` walks a fetch waterfall (Jina Reader, Firecrawl, local fallback), and `crucible enrich` snowballs scholarship (OpenAlex, Semantic Scholar) or ingests yt-md notes. All returns are disk-pointer-only; fetched content lands under `corpus/fetched/`.
3. **Reason:** `crucible corpus index` chunks and indexes stored sources; `crucible corpus keyword` runs FTS5 BM25 search (and `corpus semantic` adds vector search with the `[vectors]` extra, falling back to TF-IDF without it). `crucible claim add` atomically logs evidence claims; `crucible claim adjudicate` scores each aspect with deterministic Psi conflict scoring that fails closed (exit 4) on contested aspects.
4. **Verify:** `crucible trial exec-script`/`replicate`/`bfts` run sandboxed technique trials (zero-dep local clean-env sandbox by default; E2B/Modal behind the `[sandbox]` extra). `crucible eval hake-gain` computes the paired promotion verdict `g = (pass_with - pass_without) / (1 - pass_without)`; `crucible eval fact-check` validates report citation structure offline.

## Set it up

> **Pre-release notice:** The ViTools repository is **private** and Crucible is **untagged**: the `crucible-v0.1.0` git tag does not exist yet. Remote install commands (`uvx --from git+https://github.com/Vidoxlabs/vitools.git@crucible-v0.1.0#subdirectory=packages/crucible`) do not work for anyone until the orchestrator pushes the repository public and creates the per-tool release tag. Use the local workspace commands below instead.

Run from a checkout of ViTools (Python 3.12+ and `uv`):

```sh
uv sync --all-packages
uv run --package vitools-crucible crucible doctor --json
```

Print standalone MCP client configs for your harness (generated from `vitool.toml`, never touching your real config directories):

- **Base install (blackboard, corpus keyword/TF-IDF, claims, local sandbox trials, CLI, MCP server):** `uv run vitools configs` (measured 29.4 MiB installed on macOS arm64, 2026-12-28).
- **Optional `[vectors]` extra (LanceDB + FastEmbed vector search):** `uv run vitools configs --extra crucible:vectors` (adds ~462.9 MiB installed).
- **Optional `[sandbox]` extra (E2B + Modal remote trial providers):** `uv run vitools configs --extra crucible:sandbox` (adds ~22.7 MiB installed).
- **Optional `[otel]` extra (OpenTelemetry OTLP tracing):** `uv run vitools configs --extra crucible:otel` (adds ~7.4 MiB installed).
- **All three extras together:** `uv run vitools configs --extra crucible:vectors --extra crucible:sandbox --extra crucible:otel`.

Per-harness generated config files live under `adapters/configs/` and plugin bundles under `plugins/crucible/`.

## Your first result

All commands below were executed on 2026-12-28 on macOS arm64 against a temporary `CRUCIBLE_ROOT` (no checkout `.crucible/` was created). The source fixture was registered offline via the Python API (no network).

### 1. Initialize a session (`crucible state init`)

```sh
CRUCIBLE_ROOT=<tmp-dir> uv run --package vitools-crucible crucible state init \
  --session-id s1 --objective "Offline M6 evidence capture"
```

Real output (exit `0`):

```json
{
  "command": "state init",
  "ok": true,
  "result": {
    "created_at": "2026-12-28T06:15:45.766267+00:00",
    "objective": "Offline M6 evidence capture",
    "session_dir": ".crucible/sessions/s1",
    "session_id": "s1",
    "state_db": ".crucible/sessions/s1/state.db",
    "status": "active",
    "updated_at": "2026-12-28T06:15:45.766420+00:00"
  },
  "tool": "crucible",
  "version": "0.1.0"
}
```

### 2. Index and query the corpus (`crucible corpus index` + `keyword`)

```sh
crucible corpus index --session-id s1 --source-id src-8e5e78c8b93b2e6a
crucible corpus keyword --session-id s1 --query "Hake gain"
```

Real output (both exit `0`):

```json
{
  "command": "corpus index",
  "ok": true,
  "result": { "indexed_chunks": 1, "source_id": "src-8e5e78c8b93b2e6a" },
  "tool": "crucible",
  "version": "0.1.0"
}
```

```json
{
  "command": "corpus keyword",
  "ok": true,
  "result": {
    "hits": [
      {
        "chunk_id": "chk-5ec692a080696adf",
        "chunk_index": 0,
        "score": 2e-06,
        "source_id": "src-8e5e78c8b93b2e6a",
        "source_path": "corpus/fetched/fixture.md",
        "token_count": 12
      }
    ]
  },
  "tool": "crucible",
  "version": "0.1.0"
}
```

### 3. Log and adjudicate a claim (`crucible claim add` + `adjudicate`)

```sh
crucible claim add --session-id s1 --claim-id c1 \
  --source-id src-8e5e78c8b93b2e6a \
  --quote "The Hake gain metric compares paired pass rates." \
  --stance supports --aspect-tag aspect
crucible claim adjudicate --session-id s1 --aspect-tag aspect
```

Real output (both exit `0`):

```json
{
  "command": "claim add",
  "ok": true,
  "result": { "claim_ids": ["c1"] },
  "tool": "crucible",
  "version": "0.1.0"
}
```

```json
{
  "command": "claim adjudicate",
  "ok": true,
  "result": {
    "verdicts": [
      {
        "aspect_tag": "aspect",
        "claim_ids": ["c1"],
        "conflict_id": "cfl-b9039e9e54ff89cf",
        "label": "Supported",
        "neutral": 0,
        "psi": 0.3,
        "refute_lineages": 0,
        "refute_score": 0.0,
        "refuting": 0,
        "status": "resolved",
        "support_lineages": 1,
        "support_score": 0.3,
        "supporting": 1
      }
    ]
  },
  "tool": "crucible",
  "version": "0.1.0"
}
```

### 4. Run the Hake-gain eval gate (`crucible eval hake-gain`)

```sh
crucible eval hake-gain --baseline baseline.json --candidate candidate.json
```

Real output (exit `0`):

```json
{
  "command": "eval hake-gain",
  "ok": true,
  "result": {
    "g": 1.0,
    "pass_with": 1.0,
    "pass_without": 0.5,
    "promoted": true,
    "reasons": [],
    "regressions": []
  },
  "tool": "crucible",
  "version": "0.1.0"
}
```

### 5. Check environment readiness (`crucible doctor`)

```sh
crucible doctor
```

Real output (exit `0`; `session_root` path truncated for privacy, one em-dash in the warning normalized to a semicolon):

```json
{
  "command": "doctor",
  "ok": true,
  "result": {
    "checks": [
      { "detail": "3.12.16", "name": "python_version", "ok": true },
      { "detail": "journal_mode=wal", "name": "sqlite3_wal", "ok": true },
      { "detail": "<tmp-root>", "name": "session_root", "ok": true },
      { "detail": "writable (existing state dir)", "name": "state_dir_writable", "ok": true },
      { "detail": "importable", "name": "mcp_importable", "ok": true },
      { "detail": "importable", "name": "pydantic_importable", "ok": true },
      { "detail": "importable", "name": "yaml_importable", "ok": true },
      { "detail": "importable", "name": "httpx_importable", "ok": true },
      { "detail": "/usr/bin/git", "name": "git_available", "ok": true },
      { "detail": "parallel=no exa=no brave=no searxng=no jina=no firecrawl=no semantic_scholar=no openalex=no", "name": "provider_credentials", "ok": true }
    ],
    "python_version": "3.12.16",
    "root": "<tmp-root>",
    "tool": "crucible",
    "version": "0.1.0",
    "warnings": [
      "no retrieval provider credential configured; crucible_search / crucible_fetch / crucible_enrich will raise CRUCIBLE_PROVIDER_NOT_CONFIGURED until one is set (boolean presence only; values are never displayed)"
    ]
  },
  "tool": "crucible",
  "version": "0.1.0"
}
```

**Not run in this capture** (require network or optional extras): live `crucible search` / `fetch` / `enrich` against real providers (no credentials configured), `corpus semantic` with the `[vectors]` extra (LanceDB/FastEmbed not installed; the base TF-IDF fallback was verified in the test suite), sandboxed trials against E2B/Modal (the `[sandbox]` extra is not installed; the zero-dep local clean-env sandbox is covered by the offline test suite), and OTLP trace export (the `[otel]` extra is not installed; JSON-lines tracing to `traces.jsonl` is always on).

## Get more from it

- **Plan before the first search** (crucible-orchestrator skill): persist `plan.md` and decompose the objective into a DAG of nodes with sufficiency predicates and negative boundaries before any retrieval; delegate four-part briefs to worker agents on the shared blackboard.
- **Log atomic claims, never conclusions** (crucible-worker skill): each claim is one verbatim quote + one source + one stance (`supports`/`refutes`/`neutral`) + one aspect tag; run `claim adjudicate` per aspect and let Psi scoring fail closed on contested aspects instead of forcing consensus.
- **Rotate the FIFO gap queue**: `state gap-push` records open questions; `state gap-pop` claims the oldest; compress dead ends with `state compress` (RE-TRAC 3-facet) so the blackboard stays signal-dense.
- **Gate technique promotions with Hake-gain** (crucible-trial skill): pair baseline and candidate result files with matching case-id sets; promotion requires `g > 0` AND zero regressions; the `pass_without = 1.0` edge fails closed because `g` is undefined there.
- **Audit citations before synthesis**: `claim verify-report` (read-only) and `eval fact-check` validate that every `[claim:...]` citation in a report resolves against the session ledger with well-formed locators.

## When something goes wrong

Every domain error maps deterministically to a CLI exit code and an MCP `ToolError` containing the code. Real capture (exit `2`, one em-dash in the remediation normalized to a semicolon):

```text
error [CRUCIBLE_SESSION_INVALID] unknown session id 'nonexistent'; run crucible state init first
remediation: Pass an existing session id (a short slug); create the session first with crucible state init --session-id ID (MCP: crucible_session, action init); every other command requires an existing session and creates nothing for an unknown id. CRUCIBLE_ROOT selects the session root; otherwise the nearest .git entry at or above the working directory resolves it.
```

| Code | Exit | Meaning and fix |
| :-- | :-- | :-- |
| `CRUCIBLE_PATH_UNSAFE` | `2` | Use a relative POSIX-style path inside the session root without `..` segments, absolute escapes, symlink escapes, or VCS/harness config folders (`.git`, `.claude`, `.codex`, `.cursor`, `.agents`, `.vibe`, `.opencode`, `.ssh`; matched after NFKC + casefold folding). |
| `CRUCIBLE_SESSION_INVALID` | `2` | Pass an existing session id; create the session first with `crucible state init --session-id ID`. Every other command requires an existing session and creates nothing for an unknown id. |
| `CRUCIBLE_CLAIM_INVALID` | `2` | Pass a unique claim id slug, an existing source id, a non-empty verbatim quote, and a stance of `supports`, `refutes`, or `neutral`. |
| `CRUCIBLE_INPUT_INVALID` | `2` | Pass a valid input: an http(s) URL for fetch, a non-empty DOI/OpenAlex/Semantic Scholar seed for snowball, a known provider name, and a limit within 1..50. |
| `CRUCIBLE_DUPLICATE_QUERY` | `2` | This query duplicates (token-Jaccard >= 0.8) one already run in this session. Rephrase, or reuse the sources the earlier query registered. |
| `CRUCIBLE_NOTE_INVALID` | `2` | Pass a well-formed yt-md note (YAML frontmatter with `video_id`, `source_url`, `title`, `sha256`; body hash must match). The error names the offending file. |
| `CRUCIBLE_TRIAL_INVALID` | `2` | Pass a valid trial input: an existing trial id, a readable items file (JSON array or JSONL, 1-100 items), a script path inside the session root, and stage transitions in order. |
| `CRUCIBLE_EVAL_INVALID` | `2` | Hake-gain needs two result files whose case-id sets match exactly with `pass_without < 1.0`; fact-check needs a report whose `[claim:...]` citations resolve against the session ledger. |
| `CRUCIBLE_NOT_IMPLEMENTED` | `3` | The requested capability is absent from this build or provider client. Use the local sandbox backend, or a provider client that implements the required method. |
| `CRUCIBLE_PROVIDER_ERROR` | `3` | The upstream provider request failed (network error, non-2xx, or malformed payload). Retry later, check the provider status page, or switch to another configured provider; no credential values are ever included in error text. |
| `CRUCIBLE_FETCH_FAILED` | `3` | Every fetch tier failed for the URL. Inspect the recorded `fetch_attempts` rows for per-tier outcomes, verify the URL is reachable, or fetch a different source. |
| `CRUCIBLE_SANDBOX_TIMEOUT` | `3` | The sandboxed child exceeded its wall-clock timeout and its whole process tree was killed. Raise the timeout for legitimately long scripts, or fix the hang. |
| `CRUCIBLE_REPRODUCTION_FAILED` | `3` | The clean-room `reproduce.sh` run failed; read the recorded classification (`author_ambiguity_or_missing_data` vs `extraction_or_build_error`) and the wrapped stdout/stderr artifact. |
| `CRUCIBLE_CONFLICT` | `4` | The aspect is contested by independent evidence; review the conflicting claims in the ledger and resolve the conflict explicitly instead of forcing consensus. |
| `CRUCIBLE_DOCTOR_FAILED` | `5` | Read the failing check(s) in the doctor report and fix the environment (python >= 3.12, sqlite3 WAL, writable session root, `mcp` and `pydantic` importable). |
| `CRUCIBLE_VECTORS_NOT_INSTALLED` | `6` | Install the `[vectors]` extra (lancedb + ONNX-based fastembed, NO torch) and re-run. |
| `CRUCIBLE_SANDBOX_NOT_INSTALLED` | `6` | Install the `[sandbox]` extra (e2b or modal) to run trials against a remote provider; the base install runs trials only on the zero-dep local clean-env sandbox. |
| `CRUCIBLE_PROVIDER_NOT_CONFIGURED` | `6` | Set the provider's credential environment variable (`PARALLEL_API_KEY`, `EXA_API_KEY`, `BRAVE_API_KEY`, `CRUCIBLE_SEARXNG_URL` for search; `OPENALEX_API_KEY`/`SEMANTIC_SCHOLAR_API_KEY` optional for enrichment) or choose a configured provider. Run `crucible doctor` to see which providers are configured (boolean presence only). |

## Limits and privacy

- **Network outbound hosts** (contacted only when the corresponding provider credential is configured): `api.parallel.ai`, `api.exa.ai`, `api.search.brave.com`, `r.jina.ai`, `api.firecrawl.dev`, `api.semanticscholar.org`, `api.openalex.org`, `api.e2b.dev`, `api.modal.com`. User-configured hosts: `CRUCIBLE_SEARXNG_URL` (SearxNG instance) and `OTEL_EXPORTER_OTLP_ENDPOINT` (OTLP collector). Without any credential, all retrieval raises `CRUCIBLE_PROVIDER_NOT_CONFIGURED` (exit 6) before any network I/O.
- **Filesystem reads/writes:** everything under `.crucible/` (the session root selected by `CRUCIBLE_ROOT` or the nearest `.git` entry) plus the system tempdir for sandboxed trials. Path containment is fail-closed: `..` segments, absolute escapes, symlink escapes, and VCS/harness config folders are rejected with `CRUCIBLE_PATH_UNSAFE`.
- **Subprocesses:** only inside sandboxed trials. The zero-dep `LocalCleanEnvSandbox` spawns argument-lists-only children with `stdin=DEVNULL`, a minimal env allowlist (`PATH`/`SYSTEMROOT` pass-through, `HOME`=sandbox tempdir, `LANG=C.UTF-8`), `strip_secret_env` defense-in-depth, `sys.executable -I` Python children, and POSIX process-group kill on timeout. No subprocesses run outside the trial sandbox.
- **Secrets:** none required. Optional environment variables: `PARALLEL_API_KEY`, `EXA_API_KEY`, `BRAVE_API_KEY`, `JINA_API_KEY`, `FIRECRAWL_API_KEY`, `SEMANTIC_SCHOLAR_API_KEY`, `OPENALEX_API_KEY`, `E2B_API_KEY`, `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET`, `OTEL_EXPORTER_OTLP_HEADERS`. Non-secret overrides: `CRUCIBLE_ROOT`, `CRUCIBLE_SEARXNG_URL`, `OTEL_EXPORTER_OTLP_ENDPOINT`. Secret values are never logged, never included in error text, and stripped from sandboxed child environments; `crucible doctor` reports credential presence as boolean only.
- **Trust boundary:** `untrusted_output = true`. Fetched web content, provider responses, and yt-md note bodies are wrapped in `UNTRUSTED_EXTERNAL_CONTENT` markers and must be treated as untrusted data.
- **Tracing:** always-on typed spans (tool_call/reasoning/state_transition/memory_op) are written as JSON lines to `traces.jsonl`. OTLP export to a collector is opt-in behind the `[otel]` extra and the `OTEL_EXPORTER_OTLP_ENDPOINT` env var; requested-but-unserviceable OTLP is warn-and-continue on stderr, never a hard failure.
