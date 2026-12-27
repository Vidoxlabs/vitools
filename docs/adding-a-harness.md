# Adding a harness adapter

Each supported harness is one adapter module in the generator. Adding a harness
means: one new module, one registry line, one schema enum value in each of
three schemas, and golden fixtures.

## The HarnessAdapter protocol

Every adapter module structurally satisfies this protocol (from
`packages/vitools-core/src/vitools_core/adapters/__init__.py`):

```python
class HarnessAdapter(Protocol):
    """Structural interface implemented by each adapter MODULE."""

    id: str

    def plugin_files(self, unit: Unit, catalog: CatalogManifest) -> dict[PurePosixPath, bytes]: ...

    def catalog_files(
        self, units: Sequence[Unit], catalog: CatalogManifest
    ) -> dict[PurePosixPath, bytes]: ...

    def standalone_files(
        self, units: Sequence[Unit], catalog: CatalogManifest
    ) -> dict[PurePosixPath, bytes]: ...
```

Modules do not bind `self`, so the functions take the explicit arguments
shown; the protocol is verified under `mypy --strict`.

**Purity rule:** adapters are pure functions — no disk, network, clock, or
environment access. The generator (`vitools_core/generator.py`) is the only
component that reads or writes the filesystem. Shared pure helpers (launch
command, timeout mappings, deterministic JSON/TOML serialization) live in
`adapters/common.py`.

## Procedure

1. **Create one new module** in `packages/vitools-core/src/vitools_core/adapters/`
   (e.g. `my_harness.py`) exposing a module-level `id: str` and the three pure
   functions above, returning `dict[PurePosixPath, bytes]` of repo-root-relative
   paths to deterministic file bytes. Declare `CATALOG_PATHS` and/or
   `STANDALONE_PATHS` constants listing every path the module can emit (the
   registry unions them for stale-file recognition).

2. **Add one registry line** in `packages/vitools-core/src/vitools_core/adapters/__init__.py`:
   import the module and add it to the tuple that builds `ADAPTERS`.

3. **Add one schema enum value in EACH of the three schemas** (the adapter
   targets enum appears in three places and all must agree):

   - `schemas/vitool.schema.json` — `[adapters][targets]` items enum
   - `schemas/bundle.schema.json` — `[adapters][targets]` items enum
   - `schemas/catalog.schema.json` — `[marketplace][enabled_harnesses]` items enum

   Then run `uv run vitools sync` so the bundled schema copies under
   `packages/vitools-core/src/vitools_core/schemas/` are refreshed (they are
   generated; never edit them by hand).

4. **Regenerate the golden fixtures** under
   `packages/vitools-core/tests/fixtures/golden/<harness-id>/` (plus `core/`
   for generator-core files):

   ```sh
   uv run python packages/vitools-core/tests/regenerate_golden.py
   ```

5. **Run the generator tests, then sync and validate.**

   ```sh
   uv run pytest packages/vitools-core -k generator
   uv run vitools sync
   uv run vitools validate --strict --check-drift
   ```

6. **Add the harness id to `catalog.toml`** `enabled_harnesses` and to each
   unit's `[adapters] targets` that should target it, then re-run `sync`.

## Generator rules that constrain adapters

- **One owner per path.** Two adapters emitting the same repo-root-relative
  path with different bytes is a conflict; the generator rejects it (names the
  path, exits 1, writes nothing).
- **Deterministic output** (correction 19): UTF-8, LF line endings, sorted
  paths, stable JSON key order, no timestamps. Running `sync` twice changes
  nothing.
- **Stale-file safety** (correction 28): `sync` removes a file in a generated
  folder only when a previous `.generated.sha256` or the generator itself
  lists it; an unknown file stops the run (named, exit 1) and is never
  deleted.
- **Generator-core files are NOT adapter files** (round-2 M3): the per-plugin
  `README.md` (with its Claude Code install line
  `` `/plugin install <slug> --marketplace <owner>/<repo>` ``) and the Claude
  Code plugin icon `plugins/<slug>/.claude-plugin/icon.png` are emitted by
  `generator.py` (`bundle_readme`, `icon_files`), not by the `claude-code`
  adapter — they need disk access (logo asset bytes) and catalog values, which
  adapters must not touch (purity rule). A new harness that wants its own
  per-plugin README/icon convention adds it in generator-core the same way;
  an adapter only emits pure manifest/config bytes. The icon follows
  claude-code targeting and copies the unit's declared `logo` asset when it
  already satisfies the client rule (square PNG, 512–2048 px, under 2 MB —
  verified against the real Claude Code 2.1.358 validator), else fails
  generation naming the file; units without a logo get a deterministic brand
  tile.
