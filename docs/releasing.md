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

## What the release workflow does

`.github/workflows/release.yml` triggers **only** on tags matching `*-v*` and:

1. **Verifies the tag** via `scripts/verify_release_tag.py <tag>` — exits 1 on
   any mismatch (tag format, tool slug, version agreement) before anything is
   built; prints `tool=`/`package=`/`version=` outputs on success.
2. **Builds the wheel:** `uv build --package <package> --out-dir dist`.
3. **Exports a CycloneDX 1.5 SBOM:**
   `uv export --package <package> --format cyclonedx1.5 --frozen --output dist/<tool>.sbom.cdx.json`.
4. **Writes SHA-256 digests** of the wheel and SBOM into `dist/SHA256SUMS`.
5. **Uploads the artifacts** (`dist/`) as a workflow artifact named
   `<tool>-<version>`.

All actions are pinned to full-length commit SHAs; permissions are
`contents: read`; no secrets are declared. The workflow has **not been
exercised end-to-end** — no per-tool tags exist yet.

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

   Pushing the tag triggers `.github/workflows/release.yml`.

3. **Create the GitHub release** from the tag, attaching the workflow's
   build artifacts (wheel, SBOM, `SHA256SUMS`).

4. **Register the marketplaces** (per-harness marketplace registration; see
   [docs/install.md](install.md) for the per-harness install commands that
   become valid once the repo is public and tagged).
