# Releasing

## Versioning

Versions are [SemVer](https://semver.org/) and synchronized across three
places, which the validator keeps in agreement (`version-agreement` rule):

1. `tool.version` in `packages/<slug>/vitool.toml` (or `bundle.version` in
   `bundles/<slug>/bundle.toml`)
2. `project.version` in the same package's `pyproject.toml`
3. The generated manifests under `plugins/<slug>/` (refreshed by `sync`)

For `launch_strategy = "uvx-git"`, `runtime.git_ref` must be
`<slug>-v<version>` and `vitools validate` checks it against the tool's name
and version (the `git-ref` rule; other launch strategies do not fetch from
git, so the rule does not apply to them).

## Bumping a version

```sh
uv run vitools bump <slug> <version>
```

`bump` updates every authored version field and `git_ref` together, then
re-runs `vitools sync` so generated files stay consistent. Exit codes:
unknown slug → 2, malformed SemVer → 2, not-greater version → 1. It also
updates `src/<pkg>/__init__.py` `__version__` when it still equals the old
version. After bumping, run the aggregate gate:

```sh
uv run vitools check
```

## Per-tool tags

Releases use **per-tool tags** `<tool>-v<version>` (e.g. `yt-md-v0.1.0`) —
never a single repo-wide tag (correction 20). The tag name is verified against
the tool's manifest before anything is built.

## The single release script

`scripts/release.py` is the **one** release script (decision recorded in
`docs/decisions.md`, 2026-12-27 R2-M4). Both the release workflow and CI call
it; no other script or workflow builds release artifacts. It runs this
pipeline:

1. **Verifies the tag** against the tool manifests — `<tool>-v<version>`
   where name and version come from that tool's `vitool.toml` (logic shared
   with `scripts/verify_release_tag.py`, which remains as the standalone
   tag-check CLI). It refuses with a clear message and exit 1 on a malformed
   tag, an unknown tool, a bundle slug, or a version mismatch — **before**
   anything is built.
2. **Builds the wheel:** `uv build --wheel --package <package> --out-dir <dir>`.
3. **Exports a CycloneDX 1.5 SBOM:**
   `uv export --package <package> --format cyclonedx1.5 --frozen --output-file <dir>/<tool>.sbom.cdx.json`.
4. **Writes SHA-256 digests** of the wheel and SBOM to `<dir>/SHA256SUMS`
   (sha256sum-compatible format, computed in Python so it works on Windows
   runners too).
5. With `--verify-install`, **proves the built wheel installs** in a clean
   temp venv outside the workspace (base dependencies only — the `[asr]`
   extra is never installed): `<tool> --version` exits 0 and a real
   `<tool>-mcp` stdio handshake (initialize → tools/list, exact tool parity)
   passes.
6. **Real mode only** (never with `--dry-run`): creates a **DRAFT** GitHub
   release attaching the wheel, SBOM, and digests
   (`gh release create --draft --verify-tag`). A dry-run never creates a
   release or a tag.

Usage:

```sh
# Rehearsal (what CI runs on every pull request; no release, no tag):
uv run python scripts/release.py --dry-run --verify-install --out-dir dist

# Rehearsal with an explicit synthetic tag name (string argument only):
uv run python scripts/release.py --dry-run --out-dir dist yt-md-v0.1.0

# Real mode (ONLY .github/workflows/release.yml runs this, on a tag push):
uv run python scripts/release.py <tag> --out-dir dist
```

The tag comes from the positional argument, else from the tag-event
environment (`GITHUB_REF_TYPE=tag` + `GITHUB_REF_NAME`), else — in `--dry-run`
only — it is derived from the first tool manifest (a synthetic tag name used
as a string argument only; no git tag is created). Exit codes: 0 success,
1 any failure with a clear stderr message, 2 bad usage. Every subprocess call
uses an argument list (never `shell=True`), always has a timeout, and detaches
stdin. Real mode requires `GH_TOKEN` or `GITHUB_TOKEN` in the environment and
refuses before calling `gh` when neither is set.

## CI dry-run (release rehearsal)

The `release-dry-run` job in `.github/workflows/ci.yml` runs on every push and
pull request, on **all three OSes** (ubuntu-latest, macos-15, windows-latest):

- runs `uv run python scripts/release.py --dry-run --verify-install --out-dir dist`
  with the tag derived from the manifest (synthetic, never a real tag);
- uploads the outputs (wheel, SBOM, `SHA256SUMS`) as a build artifact named
  `release-dry-run-<os>` (`actions/upload-artifact`, pinned to a commit SHA).

What CI covers: tag verification, wheel build, SBOM export, digest writing,
the clean-venv wheel install with base dependencies, `yt-md --version`, and
the real MCP stdio handshake — on all three OSes. What CI does **not** cover:
the real-mode `gh release create --draft` call (it needs a real tag push and
the workflow token; it is code that runs later, exercised only by unit tests
with a faked subprocess seam) and publishing a release (owner-only, manual).

## The release workflow (drafts only)

`.github/workflows/release.yml` triggers **only** on tags matching `*-v*` and
runs the same script in real mode. **Only this workflow may create GitHub
releases, and only DRAFTs** — the script passes `--draft`, so a tag push can
never produce a published release. The workflow grants `contents: write`
solely to create the draft; it performs no other writes. It also uploads the
artifacts as a secondary copy named `<tool>-<version>`. Publishing the draft
is an owner-only manual action (below).

All actions are pinned to full-length commit SHAs. The workflow has **not been
exercised end-to-end** — no per-tool tags exist yet; the real-mode path is
covered by unit tests (faked subprocess) and the dry-run path runs in CI on
every pull request.

## Owner-only actions

> **The build agent may not run these.** They require owner credentials and
> owner judgment. Recorded here so the procedure is complete.

1. **Make the repository public** (installs require it — correction 21):
   change the GitHub repository visibility from private to public.

2. **Create and push the per-tool tag** (from the repository root, on the
   integrated release commit):

   ```sh
   git tag <tool>-v<version>        # e.g. git tag yt-md-v0.1.0
   git push origin <tool>-v<version>
   ```

   Pushing the tag triggers `.github/workflows/release.yml`, which verifies
   the tag, builds the artifacts, and creates a **draft** release attaching
   the wheel, SBOM, and `SHA256SUMS`.

3. **Review and publish the draft release** (owner judgment): open the draft
   created by the workflow, verify the attached artifacts against
   `SHA256SUMS`, edit the notes if needed, and publish. Nothing publishes
   automatically.

4. **Register the marketplaces** (per-harness marketplace registration; see
   [docs/install.md](install.md) for the per-harness install commands that
   become valid once the repo is public and tagged).
