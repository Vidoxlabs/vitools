"""Deterministic generator for every harness file (``vitools sync``).

The generator is the ONLY component that touches the filesystem. It loads the
authored units + catalog, calls the registered pure adapters
(:mod:`vitools_core.adapters`), adds generator-core files (vendored skill/asset
copies, per-bundle ``README.md`` and ``.generated.sha256``, ``docs/catalog.md``,
and the bundled schema copies), detects write conflicts, and writes the result.

Determinism (correction 19): UTF-8, LF line endings, sorted paths, stable JSON
key order, no timestamps. Running ``sync`` twice changes nothing.

Stale-file safety (correction 28): ``sync`` removes generated files for units
that no longer exist, but ONLY files that a previous ``.generated.sha256`` or
the generator itself lists. An UNKNOWN file inside a generated folder stops the
run (named, exit 1); unknown files are never deleted.
"""

from __future__ import annotations

import contextlib
import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from vitools_core.adapters import (
    ADAPTERS,
    CATALOG_LEVEL_PATHS,
    STANDALONE_LEVEL_PATHS,
)
from vitools_core.adapters.common import is_targeted, marketplace_repo_slug, unit_info
from vitools_core.errors import CommandError
from vitools_core.manifest import (
    SCHEMA_NAMES,
    CatalogManifest,
    ManifestError,
    Unit,
    load_catalog,
    load_units,
    path_stays_inside,
    resolve_root,
)
from vitools_core.png import (
    MAX_ICON_BYTES,
    MAX_ICON_SIDE,
    MIN_ICON_SIDE,
    brand_tile_png_bytes,
    parse_brand_color,
    png_dimensions,
)

# Directories whose entire contents are generator-owned (correction 28).
GENERATED_DIRS: tuple[str, ...] = (
    "plugins",
    "adapters/configs",
    ".claude-plugin",
    ".cursor-plugin",
    ".agents/plugins",
)

# Root-level generated files (not inside a generated directory).
GENERATED_ROOT_FILES: tuple[str, ...] = ("skills.sh.json",)

# Generator-core output paths beyond the adapters' declared paths.
CORE_PATHS: tuple[PurePosixPath, ...] = (PurePosixPath("docs/catalog.md"),)

_BUNDLED_SCHEMA_DIR = PurePosixPath("packages/vitools-core/src/vitools_core/schemas")

_MANIFEST_NAME = ".generated.sha256"


class GenerationError(Exception):
    """Generation cannot proceed (conflict, unknown file, or broken manifest)."""


@dataclass(frozen=True)
class SyncResult:
    """The outcome of one ``sync`` run."""

    root: Path
    written: tuple[PurePosixPath, ...]
    unchanged: tuple[PurePosixPath, ...]
    removed: tuple[PurePosixPath, ...]
    dry_run: bool


@dataclass(frozen=True)
class DriftResult:
    """The outcome of a ``--check-drift`` comparison."""

    root: Path
    drifted: tuple[PurePosixPath, ...]
    """Desired files whose on-disk bytes differ or that are missing."""

    unexpected: tuple[PurePosixPath, ...]
    """On-disk files in generated folders that the generator does not produce."""

    @property
    def ok(self) -> bool:
        return not self.drifted and not self.unexpected


# ---------------------------------------------------------------------------
# Pure computation
# ---------------------------------------------------------------------------


def _merge(
    into: dict[PurePosixPath, bytes],
    new: dict[PurePosixPath, bytes],
    owner: str,
) -> None:
    """Merge ``new`` into ``into``, rejecting conflicting bytes for one path.

    Identical bytes from two owners are allowed; different bytes for the same
    path raise :class:`GenerationError` (one owner per path by design).
    """
    for path, data in new.items():
        existing = into.get(path)
        if existing is not None and existing != data:
            raise GenerationError(
                f"conflict at {path}: {owner} produces different bytes than the "
                "previous owner; each generated path must have exactly one owner"
            )
        into[path] = data


def shippable_units(units: Sequence[Unit]) -> list[Unit]:
    """Units allowed to produce generated output.

    Round-2 M1 (Task 3): a bundle with NO skills ships nothing — no
    ``plugins/<slug>/`` directory, no marketplace entry, no skills.sh
    grouping, no standalone config entry, no ``docs/catalog.md`` listing.
    The authored bundle still exists and ``vitools list`` still shows it
    (recorded in docs/decisions.md). Tools always ship: their plugin
    envelope carries code entrypoints, not only skills.
    """
    return [unit for unit in units if unit.kind != "bundle" or unit.skills]


def compute_adapter_files(
    units: Sequence[Unit], catalog: CatalogManifest
) -> dict[PurePosixPath, bytes]:
    """Call every registered adapter and merge their output (pure, no disk).

    Raises :class:`GenerationError` if two adapters write different bytes to one
    path.
    """
    files: dict[PurePosixPath, bytes] = {}
    for harness_id, adapter in ADAPTERS.items():
        for unit in units:
            _merge(
                files,
                adapter.plugin_files(unit, catalog),
                f"{harness_id}.plugin_files[{unit.slug}]",
            )
        _merge(files, adapter.catalog_files(units, catalog), f"{harness_id}.catalog_files")
        _merge(
            files,
            adapter.standalone_files(units, catalog),
            f"{harness_id}.standalone_files",
        )
    return files


def bundle_readme(unit: Unit, catalog: CatalogManifest) -> bytes:
    """Human-readable per-bundle ``README.md`` (deterministic, no timestamps).

    Round-2 M3: the Install section carries the one-step Claude Code install
    line ``/plugin install <slug> --marketplace <owner>/<repo>`` (owner/repo
    derived from ``catalog.toml``) — the real Claude Code 2.1.358 validator
    advises exactly this line when it is missing (owner requirement).
    """
    lines = [
        f"# {unit.display_name}",
        "",
        unit.description,
        "",
        f"- Version: {unit.version}",
        f"- Kind: {unit.kind}",
        f"- Slug: `{unit.slug}`",
        "",
        "## Skills",
        "",
    ]
    if unit.skills:
        for ref in unit.skills:
            lines.append(f"- `{ref.name}` ({ref.role})")
    else:
        lines.append("(none)")
    lines += [
        "",
        "## Install",
        "",
        f"Claude Code (2.1.275+): `/plugin install {unit.slug} "
        f"--marketplace {marketplace_repo_slug(catalog)}`",
        "",
        "See `docs/install.md` in the repository root for per-harness install steps.",
        "",
        "<!-- GENERATED by `uv run vitools sync` - do not edit by hand. -->",
        "",
    ]
    return "\n".join(lines).encode("utf-8")


def icon_files(units: Sequence[Unit], catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Build each unit's Claude Code plugin icon (round-2 M3, owner requirement).

    Emitted at ``plugins/<slug>/.claude-plugin/icon.png`` only for units that
    target ``claude-code`` (the same targeting as ``.claude-plugin/plugin.json``).
    The real Claude Code 2.1.358 validator looks for an icon at
    ``.claude-plugin/icon.png`` (or ``assets/icon.png`` / a similar path) and
    requires a SQUARE PNG, 512-2048 px on each side, under 2 MB.

    A unit with a declared ``logo`` asset contributes that file's bytes when
    they already satisfy the rule (verified by parsing the PNG IHDR — the
    generator never re-encodes pixels it cannot decode). A missing,
    unreadable, or non-compliant logo raises :class:`GenerationError` naming
    the file and the rule, so the author fixes the asset instead of the
    generator silently substituting art. Units without a logo get a
    deterministic generated placeholder: the brand tile in the unit's brand
    color (default #1A73E8).
    """
    files: dict[PurePosixPath, bytes] = {}
    for unit in units:
        if not is_targeted(unit, catalog, "claude-code"):
            continue
        info = unit_info(unit)
        icon = _unit_icon_bytes(unit, info.logo, info.brand_color)
        files[PurePosixPath("plugins", unit.slug, ".claude-plugin", "icon.png")] = icon
    return files


def _unit_icon_bytes(unit: Unit, logo: str | None, brand_color: str | None) -> bytes:
    """The icon bytes for one unit (see :func:`icon_files` for the rules)."""
    if logo is None:
        return brand_tile_png_bytes(MIN_ICON_SIDE, parse_brand_color(brand_color))
    if unit.package_dir is None:
        raise GenerationError(
            f"unit {unit.slug!r} declares logo {logo!r} but has no package directory"
        )
    if not path_stays_inside(unit.package_dir, logo):
        # Round-2 M6 review finding: fail closed — the logo is read from
        # package_dir / logo, so an escaping path would read outside the package.
        raise GenerationError(
            f"unit {unit.slug!r} logo {logo!r} escapes the package directory "
            f"{unit.package_dir}; refusing to read it (fix: correct the manifest's "
            "logo path — it must be relative, contain no '..', and stay inside the "
            "package)"
        )
    source = unit.package_dir / logo
    try:
        data = source.read_bytes()
    except OSError as exc:
        raise GenerationError(
            f"unit {unit.slug!r} logo {source} is unreadable ({exc}); the Claude Code "
            "plugin icon is copied from the declared logo asset (fix: restore the "
            "file or correct the manifest's logo path)"
        ) from exc
    dimensions = png_dimensions(data)
    if dimensions is None:
        raise GenerationError(
            f"unit {unit.slug!r} logo {source} is not a PNG; the Claude Code plugin "
            "icon requires a square PNG 512-2048 px per side under 2 MB "
            "(fix: replace the asset with a compliant PNG)"
        )
    width, height = dimensions
    problems: list[str] = []
    if width != height:
        problems.append(f"not square ({width}x{height})")
    if not (MIN_ICON_SIDE <= width <= MAX_ICON_SIDE):
        problems.append(f"side {width} px outside {MIN_ICON_SIDE}-{MAX_ICON_SIDE} px")
    if len(data) >= MAX_ICON_BYTES:
        problems.append(f"{len(data)} bytes not under 2 MB")
    if problems:
        raise GenerationError(
            f"unit {unit.slug!r} logo {source} does not satisfy the Claude Code icon "
            f"rule: {'; '.join(problems)} (fix: replace the asset with a square PNG "
            f"{MIN_ICON_SIDE}-{MAX_ICON_SIDE} px per side under 2 MB)"
        )
    return data


def catalog_markdown(units: Sequence[Unit], catalog: CatalogManifest) -> bytes:
    """Human-readable ``docs/catalog.md`` listing every unit (deterministic)."""
    lines = [
        f"# {catalog.marketplace.display_name} catalog",
        "",
        catalog.marketplace.description,
        "",
        "<!-- GENERATED by `uv run vitools sync` - do not edit by hand. -->",
        "",
    ]
    if not units:
        lines += ["(no units yet)", ""]
    for unit in units:
        lines += [
            f"## {unit.display_name} (`{unit.slug}`)",
            "",
            f"- Version: {unit.version}",
            f"- Kind: {unit.kind}",
            f"- Adapters: {', '.join(unit.adapter_targets)}",
            "",
            unit.description,
            "",
        ]
    return "\n".join(lines).encode("utf-8")


def generated_sha256(
    bundle_files: dict[PurePosixPath, bytes], bundle_prefix: PurePosixPath
) -> bytes:
    """Compute one bundle's ``.generated.sha256`` content.

    Lists every generated file in the bundle EXCEPT ``.generated.sha256``
    itself, as ``<sha256>  <relative-path>`` lines (paths relative to the bundle
    directory), sorted by path, LF endings, trailing newline.
    """
    entries: list[str] = []
    for path in sorted(bundle_files):
        if path.name == _MANIFEST_NAME:
            continue
        try:
            rel = path.relative_to(bundle_prefix)
        except ValueError:
            continue
        digest = hashlib.sha256(bundle_files[path]).hexdigest()
        entries.append(f"{digest}  {rel.as_posix()}")
    return ("\n".join(entries) + "\n").encode("utf-8")


# ---------------------------------------------------------------------------
# Disk-reading computation (vendored copies + bundled schemas)
# ---------------------------------------------------------------------------


def vendored_files(root: Path, unit: Unit) -> dict[PurePosixPath, bytes]:
    """Byte-identical copies of the unit's skills and assets (zero symlinks).

    Skills are copied from ``root/<ref.path>`` into
    ``plugins/<slug>/skills/<ref.name>/``; assets from the unit package's
    ``assets/`` directory into ``plugins/<slug>/assets/``. Symlinks are skipped
    (the validator flags them; the generator never follows or emits them).
    """
    files: dict[PurePosixPath, bytes] = {}
    for ref in unit.skills:
        if not path_stays_inside(root, ref.path):
            # Round-2 M6 review finding: fail closed — never vendor files from
            # outside the repository, even when validate was not run first.
            raise GenerationError(
                f"unit {unit.slug!r} skill {ref.name!r} claims path {ref.path!r} which "
                "escapes the repository; refusing to vendor files from outside the "
                "repo (fix: correct the [[skills]] path in the manifest — paths must "
                "be relative, contain no '..', and stay inside the repo)"
            )
        src_dir = root / ref.path
        if not src_dir.is_dir():
            continue
        for src in sorted(src_dir.rglob("*")):
            if src.is_symlink() or not src.is_file():
                continue
            rel = src.relative_to(src_dir)
            dest = PurePosixPath("plugins", unit.slug, "skills", ref.name, *rel.parts)
            files[dest] = src.read_bytes()
    if unit.package_dir is not None:
        assets_dir = unit.package_dir / "assets"
        if assets_dir.is_dir():
            for src in sorted(assets_dir.rglob("*")):
                if src.is_symlink() or not src.is_file():
                    continue
                rel = src.relative_to(assets_dir)
                dest = PurePosixPath("plugins", unit.slug, "assets", *rel.parts)
                files[dest] = src.read_bytes()
    return files


def _bundled_schema_files(root: Path) -> dict[PurePosixPath, bytes]:
    """Map each bundled schema-copy path to the root ``schemas/`` bytes."""
    files: dict[PurePosixPath, bytes] = {}
    for name in SCHEMA_NAMES:
        src = root / "schemas" / name
        if not src.is_file():
            continue
        files[_BUNDLED_SCHEMA_DIR / name] = src.read_bytes()
    return files


def compute_all_files(root: Path) -> dict[PurePosixPath, bytes]:
    """Compute the complete desired generated-file set (root-relative paths).

    Reads the authored manifests, calls the pure adapters, and adds
    generator-core files. Raises :class:`GenerationError` on broken manifests or
    write conflicts.
    """
    resolved = resolve_root(root)
    try:
        catalog = load_catalog(resolved)
    except ManifestError as exc:
        raise GenerationError(f"catalog.toml does not validate: {exc}") from exc
    units, errors = load_units(resolved)
    if errors:
        messages = "; ".join(str(error) for error in errors)
        raise GenerationError(f"unit manifest(s) do not validate: {messages}")
    # Task 3: skill-less bundles produce no generated output at all.
    units = shippable_units(units)

    files = compute_adapter_files(units, catalog)
    for unit in units:
        _merge(files, vendored_files(resolved, unit), f"core.vendored[{unit.slug}]")
        _merge(
            files,
            {PurePosixPath("plugins", unit.slug, "README.md"): bundle_readme(unit, catalog)},
            f"core.readme[{unit.slug}]",
        )
    _merge(files, icon_files(units, catalog), "core.icons")
    _merge(
        files,
        {PurePosixPath("docs/catalog.md"): catalog_markdown(units, catalog)},
        "core.catalog_markdown",
    )
    _merge(files, _bundled_schema_files(resolved), "core.bundled_schemas")

    # Per-bundle .generated.sha256, computed after every other bundle file exists.
    for unit in units:
        prefix = PurePosixPath("plugins", unit.slug)
        bundle_files = {
            path: data
            for path, data in files.items()
            if path.is_relative_to(prefix) and path.name != _MANIFEST_NAME
        }
        files[prefix / _MANIFEST_NAME] = generated_sha256(bundle_files, prefix)
    return files


# ---------------------------------------------------------------------------
# Disk scanning (stale / unknown detection)
# ---------------------------------------------------------------------------


def _scan_existing(root: Path) -> set[PurePosixPath]:
    """Return every on-disk file inside the generated folders + root files."""
    existing: set[PurePosixPath] = set()
    for folder in GENERATED_DIRS:
        folder_path = root / folder
        if not folder_path.is_dir():
            continue
        for entry in sorted(folder_path.rglob("*")):
            if entry.is_symlink() or not entry.is_file():
                continue
            existing.add(PurePosixPath(entry.relative_to(root).as_posix()))
    for name in GENERATED_ROOT_FILES:
        candidate = root / name
        if candidate.is_file() and not candidate.is_symlink():
            existing.add(PurePosixPath(name))
    return existing


def _read_previous_manifests(root: Path) -> set[PurePosixPath]:
    """Return root-relative paths listed by existing ``.generated.sha256` files.

    Each manifest lists paths relative to its bundle directory; they are
    resolved back to root-relative paths. The manifest files themselves are
    included (they are generator-owned).
    """
    previous: set[PurePosixPath] = set()
    plugins = root / "plugins"
    if not plugins.is_dir():
        return previous
    for manifest in sorted(plugins.glob(f"*/{_MANIFEST_NAME}")):
        if not manifest.is_file() or manifest.is_symlink():
            continue
        bundle_name = manifest.parent.name
        previous.add(PurePosixPath("plugins", bundle_name, _MANIFEST_NAME))
        try:
            text = manifest.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            parts = stripped.split(None, 1)
            if len(parts) != 2:
                continue
            rel = parts[1].strip()
            previous.add(PurePosixPath("plugins", bundle_name, rel))
    return previous


def _recognized_paths() -> set[PurePosixPath]:
    """Paths the generator itself lists (catalog-level, standalone, core)."""
    recognized = set(CATALOG_LEVEL_PATHS) | set(STANDALONE_LEVEL_PATHS) | set(CORE_PATHS)
    recognized.update(PurePosixPath(name) for name in GENERATED_ROOT_FILES)
    return recognized


def _is_manifest_path(path: PurePosixPath) -> bool:
    return path.name == _MANIFEST_NAME


# ---------------------------------------------------------------------------
# sync / drift
# ---------------------------------------------------------------------------


def _classify_existing(
    existing: set[PurePosixPath],
    desired: set[PurePosixPath],
    previous: set[PurePosixPath],
) -> tuple[list[PurePosixPath], list[PurePosixPath]]:
    """Split existing-not-desired files into (stale, unknown)."""
    recognized = _recognized_paths()
    stale: list[PurePosixPath] = []
    unknown: list[PurePosixPath] = []
    for path in sorted(existing):
        if path in desired:
            continue
        if path in previous or path in recognized or _is_manifest_path(path):
            stale.append(path)
        else:
            unknown.append(path)
    return stale, unknown


def sync(root: Path | None = None, *, dry_run: bool = False) -> SyncResult:
    """Generate every harness file and write it to disk (or report, if dry_run).

    Removes stale generated files listed by a previous ``.generated.sha256`` or
    the generator itself. Raises :class:`GenerationError` (naming the file)
    if an UNKNOWN file is found inside a generated folder; nothing unknown is
    deleted.
    """
    resolved = resolve_root(root)
    files = compute_all_files(resolved)
    desired = set(files)
    existing = _scan_existing(resolved)
    previous = _read_previous_manifests(resolved)
    stale, unknown = _classify_existing(existing, desired, previous)
    if unknown:
        names = ", ".join(str(path) for path in unknown)
        raise GenerationError(
            f"unknown file(s) inside generated folders (refusing to delete): {names}"
        )

    written: list[PurePosixPath] = []
    unchanged: list[PurePosixPath] = []
    for path in sorted(desired):
        disk = resolved / path
        data = files[path]
        if disk.is_file() and not disk.is_symlink() and disk.read_bytes() == data:
            unchanged.append(path)
            continue
        written.append(path)
        if not dry_run:
            disk.parent.mkdir(parents=True, exist_ok=True)
            disk.write_bytes(data)

    removed: list[PurePosixPath] = []
    for path in stale:
        removed.append(path)
        if not dry_run:
            disk = resolved / path
            if disk.is_file() and not disk.is_symlink():
                disk.unlink()
    if not dry_run:
        _remove_empty_dirs(resolved)

    return SyncResult(
        root=resolved,
        written=tuple(written),
        unchanged=tuple(unchanged),
        removed=tuple(removed),
        dry_run=dry_run,
    )


def check_drift(root: Path | None = None) -> DriftResult:
    """Recompute all generated output in memory and compare to disk.

    Returns a :class:`DriftResult` naming every drifted file (desired file whose
    bytes differ or that is missing) and every unexpected on-disk file in a
    generated folder.
    """
    resolved = resolve_root(root)
    files = compute_all_files(resolved)
    desired = set(files)
    drifted: list[PurePosixPath] = []
    for path in sorted(desired):
        disk = resolved / path
        if not disk.is_file() or disk.is_symlink() or disk.read_bytes() != files[path]:
            drifted.append(path)
    existing = _scan_existing(resolved)
    unexpected = sorted(path for path in existing if path not in desired)
    return DriftResult(root=resolved, drifted=tuple(drifted), unexpected=tuple(unexpected))


def _remove_empty_dirs(root: Path) -> None:
    """Remove now-empty generated directories left behind by stale removal."""
    for folder in sorted(GENERATED_DIRS, key=len, reverse=True):
        folder_path = root / folder
        if not folder_path.is_dir():
            continue
        # Bottom-up: remove empty subdirectories, then the folder if empty.
        for dirpath in sorted(
            (p for p in folder_path.rglob("*") if p.is_dir()),
            key=lambda p: len(p.parts),
            reverse=True,
        ):
            with contextlib.suppress(OSError):
                dirpath.rmdir()
        with contextlib.suppress(OSError):
            folder_path.rmdir()


# ---------------------------------------------------------------------------
# configs command support
# ---------------------------------------------------------------------------


def standalone_configs(
    root: Path | None = None, extras: Mapping[str, str] | None = None
) -> dict[PurePosixPath, bytes]:
    """Return every adapter's standalone config files (for ``vitools configs``).

    ``extras`` maps tool slug -> extra name or comma-separated extra list
    (``vitools configs --extra <tool>:<extra>``): the named units' server
    entries use the direct-reference install form
    ``<package>[<extras>] @ git+<repo>@<ref>#subdirectory=<dir>`` so the printed
    config installs the base package PLUS the selected extras. Every pair is validated
    against the loaded manifests; an unknown tool or an undeclared extra raises
    :class:`CommandError` with exit code 2. ``None`` (the default, also used by
    ``sync``) keeps the base-install form, byte-identical to the committed
    configs.
    """
    resolved = resolve_root(root)
    catalog = load_catalog(resolved)
    units, errors = load_units(resolved)
    if errors:
        messages = "; ".join(str(error) for error in errors)
        raise GenerationError(f"unit manifest(s) do not validate: {messages}")
    # Task 3: skill-less bundles produce no standalone config entries.
    units = shippable_units(units)
    if extras:
        _validate_extras(units, extras)
    files: dict[PurePosixPath, bytes] = {}
    for harness_id, adapter in ADAPTERS.items():
        _merge(
            files,
            adapter.standalone_files(units, catalog, extras),
            f"{harness_id}.standalone_files",
        )
    return files


def _validate_extras(units: Sequence[Unit], extras: Mapping[str, str]) -> None:
    """Validate each comma-separated extra against the loaded manifests.

    A slug may name several extras (``vectors,sandbox,otel``), which is the
    PEP 508 list rendered by :func:`adapters.common.launch_source`.  Unknown
    tools and every undeclared name raise :class:`CommandError` (exit 2).
    """
    by_slug = {unit.slug: unit for unit in units}
    for slug, extra_list in sorted(extras.items()):
        unit = by_slug.get(slug)
        if unit is None:
            known = ", ".join(sorted(by_slug)) or "(none)"
            raise CommandError(
                f"unknown tool {slug!r} in --extra {slug}:{extra_list}; known units: {known}",
                code=2,
            )
        declared = set(unit.runtime.extras) if unit.runtime is not None else set()
        for extra in extra_list.split(","):
            if extra not in declared:
                available = ", ".join(sorted(declared)) or "(none)"
                raise CommandError(
                    f"tool {slug!r} does not declare an extra named {extra!r}; "
                    f"declared extras: {available} (declare it in the tool's "
                    "vitool.toml [runtime.extras.<name>] table)",
                    code=2,
                )


@dataclass(frozen=True)
class LocalOverride:
    """One local-development MCP server override (round-2 M3 structured form).

    ``argv`` is the exact command ``vitools configs --local`` prints (joined
    with single spaces); the structured fields let ``vitools clients`` build a
    real client config from the same source of truth.
    """

    server_name: str
    argv: tuple[str, ...]
    startup_timeout_seconds: int
    timeout_seconds: int


def local_override_entries(root: Path | None = None) -> list[LocalOverride]:
    """Return one structured override per tool with an MCP entrypoint.

    These run UNCOMMITTED local code (RFC 1.3). Printed only by
    ``local_override_commands``; never written to user config folders.
    """
    resolved = resolve_root(root)
    units, errors = load_units(resolved)
    if errors:
        messages = "; ".join(str(error) for error in errors)
        raise GenerationError(f"unit manifest(s) do not validate: {messages}")
    entries: list[LocalOverride] = []
    for unit in units:
        if unit.kind != "tool" or unit.runtime is None:
            continue
        mcp = unit.entrypoints.mcp if unit.entrypoints is not None else None
        if mcp is None:
            continue
        entries.append(
            LocalOverride(
                server_name=mcp.server_name,
                argv=(
                    "uv",
                    "run",
                    "--directory",
                    str(resolved),
                    "--package",
                    unit.runtime.package_name,
                    mcp.binary,
                ),
                startup_timeout_seconds=mcp.startup_timeout_seconds,
                timeout_seconds=mcp.timeout_seconds,
            )
        )
    return entries


def local_override_commands(root: Path | None = None) -> list[str]:
    """Return ``uv run --directory <abs-repo> --package <pkg> <binary>`` per tool.

    Byte-identical to joining each :class:`LocalOverride` argv with single
    spaces (round-2 M3 refactor: the structured entries are the single source,
    this printer keeps the printed output unchanged).
    """
    return [" ".join(entry.argv) for entry in local_override_entries(root)]
