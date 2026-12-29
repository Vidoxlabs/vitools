# Authority Tiers and the Psi Conflict Scorer

This reference documents the exact constants and rules implemented in
`crucible.claims` (claims.py) and `crucible.sources` (sources.py). All values
below are owner-chosen and recorded in docs/decisions.md; the implementing
constants are the source of truth.

## Authority tier weights (facet A)

`TIER_WEIGHTS` in claims.py maps each tier letter to a weight. Unknown tiers
fail closed to 0.0 via `tier_weight()` (the lookup strips and uppercases the
tier first, then defaults to 0.0).

| Tier | Weight | Meaning |
| :-- | :-- | :-- |
| A | 1.0 | Government, educational, and builtin scholarly/institutional hosts |
| B | 0.7 | Builtin reputable-news hosts |
| C | 0.4 | Everything else (the default) |
| D | 0.1 | Builtin paywall hosts |
| unknown | 0.0 | Any tier letter outside A/B/C/D fails closed |

## Source classification order (sources.py `domain_tier`)

`domain_tier(host)` folds the host first (lowercase; userinfo, `www.` prefix,
and port stripped), then applies these rules IN ORDER — the first match wins:

1. **Paywall host -> D.** The folded host is in `PAYWALL_HOSTS`.
2. **`.gov` / `.edu` suffix or builtin scholarly host -> A.** The folded host
   ends with `.gov` or `.edu`, or is in `SCHOLARLY_HOSTS`.
3. **Builtin news host -> B.** The folded host is in `NEWS_HOSTS`.
4. **Otherwise -> C.** Any other host (including an empty/unparseable host).

Paywall classification is checked FIRST, so a paywall host never resolves to
A/B even if it would otherwise match a scholarly or news rule.

### Builtin paywall hosts (-> D)

`PAYWALL_HOSTS` (folded form): medium.com, wsj.com, ft.com, nytimes.com,
economist.com, washingtonpost.com, bloomberg.com, thetimes.co.uk,
theathletic.com, newyorker.com, foreignaffairs.com, hbr.org.

### Builtin scholarly/institutional hosts (-> A)

`SCHOLARLY_HOSTS` (folded form): arxiv.org, biorxiv.org, medrxiv.org, doi.org,
nature.com, science.org, sciencedirect.com, springer.com, link.springer.com,
wiley.com, onlinelibrary.wiley.com, ieee.org, ieeexplore.ieee.org, acm.org,
dl.acm.org, ncbi.nlm.nih.gov, pubmed.ncbi.nlm.nih.gov, nih.gov, who.int,
semanticscholar.org, openalex.org, jstor.org, tandfonline.com, sagepub.com,
plos.org, journals.plos.org, ssrn.com, core.ac.uk, europepmc.org.

### Builtin reputable-news hosts (-> B)

`NEWS_HOSTS` (folded form): reuters.com, apnews.com, bbc.com, bbc.co.uk,
npr.org, theguardian.com, aljazeera.com.

### Related demotion signals

- `is_paywall_or_login(url)` is true when the folded host is in
  `PAYWALL_HOSTS` OR any URL path segment is in `LOGIN_PATH_MARKERS`
  (login, signin, sign-in, signup, auth). In pre-crawl search scoring
  (search.py `score_hit`) such hits are multiplied by `PAYWALL_FACTOR` = 0.25.
- `path_depth(url)` counts non-empty URL path segments (root page -> 0).

## The Psi conflict scorer (claims.py `score_aspect`)

Psi scores ONE aspect tag across the stance groups {supports, refutes}.
Neutral-stance claims are counted but never scored. Per stance group g:

```
S_g = W_AUTHORITY * A_g + W_CORROBORATION * C_g + W_RECENCY * R_g
psi = S_supports - S_refutes        # in [-1, 1]
```

### Facet weights (sum to 1.0)

| Constant | Value | Facet |
| :-- | :-- | :-- |
| `W_AUTHORITY` | 0.5 | A — source authority tier |
| `W_CORROBORATION` | 0.3 | C — independent non-circular corroboration |
| `W_RECENCY` | 0.2 | R — publication recency |

### Facet A — authority (per group)

`A_g` is the MAX `tier_weight()` over the group (the strongest evidence drives
the group). Weights: A=1.0, B=0.7, C=0.4, D=0.1, unknown=0.0.

### Facet C — corroboration (per group)

`C_g = min(1, distinct_lineage_keys / CORROBORATION_FULL_LINEAGES)` with
`CORROBORATION_FULL_LINEAGES = 3` — three distinct lineages give full
corroboration credit. The lineage key (`domain_lineage_key`) is the source's
folded domain (lowercased, `www.` stripped) when a URL exists, else
`sha256:<content hash>` — so same-domain or same-content sources (circular
repetition) count ONCE.

### Facet R — recency (per group)

Per claim, `recency_score(published_at, reference)` =
`max(0, 1 - age_days / RECENCY_WINDOW_DAYS)` with `RECENCY_WINDOW_DAYS =
1825.0` (a 5-year linear window) against a caller-supplied reference instant.
Missing or unparseable dates score 0.0 (fail closed); future-dated
publications clamp to 1.0. `R_g` is the MAX recency in the group.

### Label thresholds

| Constant | Value | Rule |
| :-- | :-- | :-- |
| `SUPPORTED_THRESHOLD` | +0.15 | `psi >= +0.15` -> label `Supported` |
| `REFUTED_THRESHOLD` | -0.15 | `psi <= -0.15` -> label `Refuted` |
| (middle) | between | anything else -> label `Contested` |

Exact ties and all middle values (including empty evidence) stay `Contested`.
Unresolved ties are PRESERVED as Contested; the scorer never forces synthetic
consensus. In `state.adjudicate_aspects`, a Contested verdict keeps the
conflict row `open`; Supported/Refuted resolve it.

## Claim logging and lineage (claims.py `log_claims`)

- Allowed stances (`STANCES`): `supports`, `refutes`, `neutral`.
- Claim ids must match `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`.
- `log_claims` validates every input BEFORE the transaction, then inserts the
  whole batch in ONE `BEGIN IMMEDIATE` write transaction — all or nothing.
  Unknown session ids, unknown source ids, unknown node ids, and duplicate
  claim ids raise `CRUCIBLE_CLAIM_INVALID` (exit 2) and roll the batch back.
- Each claim's `sha256_lineage_hash` = `compute_lineage_hash(source_sha256,
  locator, verbatim_quote)` = sha256 over the canonical newline-joined UTF-8
  string `source_sha256\nlocator\nquote`.
- Report citations use the canonical forms `[claim:<id>]` and
  `[claim:<id>@<locator>]` (see `CITATION_RE` in security.py);
  `audit_report_citations` / `claim verify-report` check them read-only.

## Source identity (sources.py)

- `source_id_for(session_id, key)` = `src-<sha256(session_id + "\n" + key)[:16]>`
  — deterministic and session-scoped, so re-registering the same URL/DOI/
  watch-URL in one session converges on one row.
- Allowed modalities (`MODALITIES`): `web`, `pdf`, `youtube`, `repo`.
- `register_sources` inserts a batch in ONE `BEGIN IMMEDIATE` transaction;
  default `INSERT OR IGNORE` never clobbers fetched content, while
  `update_content=True` upserts `local_path` and `sha256` on conflict.
