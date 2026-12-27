# ViTools security model

## Trust boundaries

1. **Authored source** (`catalog.toml`, `packages/**`, `bundles/**`,
   `skills/**`, `schemas/**`) is reviewed by the owner; every change arrives
   through a branch and a diff.
2. **Generated envelopes** (`plugins/**`, marketplace catalogs,
   `adapters/configs/**`, `skills.sh.json`, `docs/catalog.md`) are produced
   deterministically by `vitools sync` from authored source. They are committed
   so marketplaces can install directly from the repository, and CI re-checks
   them for drift (from M2).
3. **Tool output at runtime is untrusted.** Any ViTool declaring
   `untrusted_output = true` (transcript text, video metadata, channel names)
   must treat that text as hostile data, never as instructions.

## Untrusted-output isolation

- External text is wrapped in explicit begin/end untrusted-text markers before
  it reaches a model, and Markdown/HTML control sequences inside it (`<!--`,
  `-->`, the marker text itself) are neutralized; headings are stripped of
  newlines and Markdown control characters.
- YAML is emitted with a safe dumper only.
- Filesystem writes fail closed: `..` traversal is rejected, symlinks are
  resolved before containment checks, and writes into VCS/config folders
  (`.git/`, `.claude/`, `.codex/`, `.cursor/`, `.agents/`, `.vibe/`,
  `.opencode/`, `~/.ssh/`) are refused.
- Output notes carry `content_trust: "untrusted_external"` and a `sha256` over
  the body (everything after the closing frontmatter `---`, UTF-8/LF) so
  tampering is detectable; a hash mismatch is a cache miss.

## Secret handling

- No secret, token, cookie, or password is ever committed. Credentials resolve
  from the user's ambient environment or OS keyring at runtime.
- Manifests declare only environment variable NAMES (`secrets_required`,
  `secrets_optional`, and non-secret `env_optional` such as `YT_MD_WORKSPACE`).
- `vitools validate` regex-scans repository text files for credential patterns
  (GitHub token prefixes, `sk-` API keys, `AKIA` AWS keys, private-key blocks,
  and `password = "..."` assignments) and fails naming the file, the rule, and
  the fix. The scanner's own source is exempt via a narrow, commented
  allow-list entry in `validator.py`.

## Dependency and supply-chain policy

- **`uvx --from git+...#subdirectory=packages/<tool>` does NOT use the
  workspace lockfile.** uvx resolves the package's own declared version ranges
  from the tagged snapshot, so every runtime dependency carries an upper bound
  (for example `>=2.9.0,<3.0.0`) so a future incompatible release cannot be
  pulled in silently.
- **Exception: `yt-dlp` is minimum-bound only.** YouTube changes its internal
  API continuously and yt-dlp exists to track it; an upper bound would freeze
  users on a broken extractor. The risk is accepted and reviewed at each
  release.
- For `uvx-git` tools, `runtime.git_ref` points at an immutable per-tool tag
  (`<tool>-v<version>`), never a mutable branch; `vitools validate` enforces
  the match against the tool's name and version (the `git-ref` rule applies
  to `launch_strategy = "uvx-git"` only).
- `uv.lock` hash changes are reviewed like code changes.

## SBOM policy

- Every tagged release (`.github/workflows/release.yml`) verifies the tag
  against the tool's manifest, builds the wheel, exports a CycloneDX 1.5 SBOM
  (`uv export --package vitools-<tool> --format cyclonedx1.5 --frozen`), and
  writes SHA-256 digests of the built artifacts.
- CI runs read-only (`permissions: contents: read`) with every action pinned
  to a full-length commit SHA, and declares no secrets.
