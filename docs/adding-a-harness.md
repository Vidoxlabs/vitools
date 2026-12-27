# Adding a harness adapter

Each supported harness is one adapter module in the generator. Adding a harness
means hand-editing **one new module, one registry file (two lines), three
schema files (one enum value in EACH), the golden-fixture repo in
`tests/conftest.py`, any tests that hardcode the harness set, `catalog.toml`,
and each unit manifest that should target it** — then regenerating the golden
fixtures and all generated files. Measured in the round-2 M5 newcomer test
(2026-12-27, dummy ninth harness): **10 hand-edited files** for a minimal
adapter that emits one marker file; see the count table at the bottom. The
older "one module, one registry line, one enum value, golden fixtures"
phrasing understates the real procedure — this document states the true count.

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
        self,
        units: Sequence[Unit],
        catalog: CatalogManifest,
        extras: Mapping[str, str] | None = None,
    ) -> dict[PurePosixPath, bytes]: ...
```

Modules do not bind `self`, so the functions take the explicit arguments
shown; as module-level functions the signatures are `plugin_files(unit,
catalog)`, `catalog_files(units, catalog)`, and `standalone_files(units,
catalog, extras=None)`.

**Signature warning (verified 2026-12-27):** `mypy --strict` does **not**
catch a module whose function signatures diverge from this protocol — an
adapter whose `standalone_files` omits the `extras` parameter passes mypy,
`sync`, and `validate`, but crashes `vitools configs` with a `TypeError`
when the generator calls it with three arguments. The guard is
`test_generator.py::test_every_adapter_module_matches_protocol_signatures`,
which pins the exact parameter names of every registered adapter. Copy the
signatures above exactly.

**Purity rule:** adapters are pure functions — no disk, network, clock, or
environment access. The generator (`vitools_core/generator.py`) is the only
component that reads or writes the filesystem. Shared pure helpers (launch
command, timeout mappings, deterministic JSON/TOML serialization) live in
`adapters/common.py`.

## Procedure

1. **Create one new module** in `packages/vitools-core/src/vitools_core/adapters/`
   (e.g. `my_harness.py`) exposing a module-level `id: str` and the three pure
   functions with the exact signatures above, returning
   `dict[PurePosixPath, bytes]` of repo-root-relative paths to deterministic
   file bytes. Declare `CATALOG_PATHS` and/or `STANDALONE_PATHS` constants
   listing every path the module can emit (the registry unions them for
   stale-file recognition).

2. **Add the registry entries** in
   `packages/vitools-core/src/vitools_core/adapters/__init__.py`: one import
   line in the `from vitools_core.adapters import (...)` block and one entry
   in the tuple that builds `ADAPTERS` — two line edits in one file.

3. **Add one schema enum value in EACH of the three schema files** (the
   adapter targets enum appears in three places and all must agree — three
   enum values in three files, not one):

   - `schemas/vitool.schema.json` — `[adapters][targets]` items enum
   - `schemas/bundle.schema.json` — `[adapters][targets]` items enum
   - `schemas/catalog.schema.json` — `[marketplace][enabled_harnesses]` items enum

   Then run `uv run vitools sync` so the bundled schema copies under
   `packages/vitools-core/src/vitools_core/schemas/` are refreshed (they are
   generated; never edit them by hand).

4. **Teach the golden-fixture repo about the harness** in
   `packages/vitools-core/tests/conftest.py`: add the harness id to
   `CATALOG_TOML`'s `enabled_harnesses` and to `GOLDEN_TOOL_TOML`'s
   `[adapters] targets` (and to `GOLDEN_BUNDLE_TARGETS` if the bundle fixture
   should target it). Without this step the regeneration in step 6 writes
   **zero** files for the new harness (`<id>: 0 file(s)`) and no
   `golden/<harness-id>/` directory appears — the golden step is vacuous.
   (Measured in the M5 newcomer test; this step was missing from the earlier
   version of this document.)

5. **Update every test that hardcodes the harness set.** Measured breakage
   when a ninth harness was added (2026-12-27):

   - `tests/test_manifest.py::test_valid_catalog_loads` asserts
     `len(enabled_harnesses) == 8` — update the count.
   - `tests/test_manifest.py::test_invalid_catalog_fails_schema` mutates the
     fixture catalog by replacing the LAST enum entry's text; appending a new
     entry after `"skills-sh"` makes the old replacement pattern silently
     no-op (the test then fails with `DID NOT RAISE`) — re-point the
     mutation at the new last entry or make it robust.
   - `tests/test_configs_extras.py::test_base_configs_unchanged_without_extras`
     asserts every standalone config file contains a server install source —
     update it if your adapter emits a standalone file that carries no server
     entry (e.g. a plain marker file).
   - `tests/test_generator.py::test_golden_covers_all_eight_harnesses` keeps
     passing (it iterates the registry) but its NAME hardcodes "eight" —
     rename it when the count changes.

   Search for other hardcoded lists with
   `grep -rn '"skills-sh"' packages/vitools-core/tests/`.

6. **Regenerate the golden fixtures** under
   `packages/vitools-core/tests/fixtures/golden/<harness-id>/` (plus `core/`
   for generator-core files):

   ```sh
   uv run python packages/vitools-core/tests/regenerate_golden.py
   ```

   Confirm the output lists a nonzero file count for the new harness id.

7. **Run the generator tests, then sync and validate.**

   ```sh
   uv run pytest packages/vitools-core -k generator
   uv run vitools sync
   uv run vitools validate --strict --check-drift
   ```

8. **Add the harness id to `catalog.toml`** `enabled_harnesses` and to each
   unit's `[adapters] targets` that should target it, then re-run
   `uv run vitools sync` and `uv run vitools validate --strict --check-drift`
   (the harness's generated files only appear once it is enabled and
   targeted).

## Hand-edited file count (measured, round-2 M5 newcomer test)

Adding a minimal ninth harness (`dummy-harness`, one marker standalone file)
took these hand edits — generated files (`plugins/**`, catalogs,
`adapters/configs/**`, bundled schema copies, `skills.sh.json`,
`docs/catalog.md`, golden fixtures) are produced by `sync` /
`regenerate_golden.py` and do not count:

| # | File | Mentioned in older doc? |
| :-- | :-- | :-- |
| 1 | `adapters/<new>.py` (new module) | yes |
| 2 | `adapters/__init__.py` (registry: import + tuple entry) | yes ("one registry line" — actually two lines) |
| 3 | `schemas/vitool.schema.json` (enum value) | yes |
| 4 | `schemas/bundle.schema.json` (enum value) | yes |
| 5 | `schemas/catalog.schema.json` (enum value) | yes |
| 6 | `tests/conftest.py` (fixture catalog + golden tool targets) | **no** |
| 7 | `tests/test_manifest.py` (hardcoded count + mutation pattern) | **no** |
| 8 | `tests/test_configs_extras.py` (server-entry assumption; only if the adapter emits a non-server standalone file) | **no** |
| 9 | `catalog.toml` (`enabled_harnesses`) | yes |
| 10 | each targeting unit's `vitool.toml` / `bundle.toml` | yes |

Items 7–8 depend on the adapter's output shape; items 1–6 and 9–10 are
unavoidable for any new harness.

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
