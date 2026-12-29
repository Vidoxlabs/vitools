"""Manifest loading for the ViTools monorepo.

Loads the authored TOML manifests (``catalog.toml``, ``packages/*/vitool.toml``,
``bundles/*/bundle.toml``) and ``skills/*/SKILL.md`` files, validates the TOML
manifests against the bundled JSON Schemas (Draft 2020-12), and exposes
pydantic models plus a unified :class:`Unit` abstraction covering both tools
and bundles.

Every loader takes an explicit ``root`` (the repository root, defaulting to
the current directory) so tests can point at temporary fixture trees. Schemas
are read from the bundled package data via :mod:`importlib.resources`, so
loading never depends on the current folder.
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, Literal

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import BaseModel, ConfigDict
from pydantic import ValidationError as PydanticValidationError

SCHEMA_NAMES: tuple[str, ...] = (
    "vitool.schema.json",
    "bundle.schema.json",
    "catalog.schema.json",
    "yt-md-note.schema.json",
)
"""The four schemas authored in ``schemas/`` and bundled as package data."""


class ManifestError(Exception):
    """A manifest file could not be loaded or failed schema validation."""

    def __init__(self, path: Path, errors: list[str]) -> None:
        self.path = path
        self.errors = errors
        super().__init__(f"{path}: " + "; ".join(errors))


# ---------------------------------------------------------------------------
# Pydantic models (mirror the JSON Schemas; the schema check runs first)
# ---------------------------------------------------------------------------


class SkillRef(BaseModel):
    """A ``[[skills]]`` entry in a tool or bundle manifest."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    path: str
    role: Literal["tool-usage", "domain-workflow", "meta-authoring"]


class Author(BaseModel):
    """The ``[author]`` table shared by tool and bundle manifests."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    email: str | None = None
    url: str | None = None


class ToolInfo(BaseModel):
    """The ``[tool]`` table of a ``vitool.toml`` manifest."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    display_name: str
    version: str
    description: str
    license: str
    category: str
    short_description: str | None = None
    keywords: list[str] = []
    homepage: str | None = None
    repository: str | None = None
    logo: str | None = None
    antigravity_logo: str | None = None
    brand_color: str | None = None
    suggested_prompts: list[str] = []


class BundleInfo(BaseModel):
    """The ``[bundle]`` table of a ``bundle.toml`` manifest."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    display_name: str
    version: str
    description: str
    license: str
    category: str
    short_description: str | None = None
    keywords: list[str] = []
    homepage: str | None = None
    repository: str | None = None
    logo: str | None = None
    brand_color: str | None = None


class ExtraPermissions(BaseModel):
    """Extra-scoped permission metadata (round-3 M5).

    Declares what installing the extra changes about the tool's runtime
    behavior, beyond the base install's ``[permissions]`` table.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    network_outbound: bool = False


class ExtraSpec(BaseModel):
    """One ``[runtime.extras.<name>]`` table (round-2 M2, extended round-3 M5).

    Declares an optional install extra (a PEP 508 optional-dependency group in
    the package's pyproject.toml) with a human-readable name, its purpose, and
    the approximate INSTALLED size it adds (not the compressed download size).
    Round-3 M5 added the owner-mandated metadata fields: extra-scoped
    ``permissions`` (e.g. ``network_outbound``), ``secrets_optional`` and
    ``env_optional`` (optional env-var NAMES the extra reads, never values).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str | None = None
    purpose: str
    approximate_installed_size_mb: float
    permissions: ExtraPermissions | None = None
    secrets_optional: list[str] = []
    env_optional: list[str] = []


class Runtime(BaseModel):
    """The ``[runtime]`` table of a tool manifest."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    language: str
    package_name: str
    package_dir: str
    launch_strategy: str
    requires_python: str | None = None
    requires_node: str | None = None
    git_repo: str | None = None
    git_ref: str | None = None
    system_dependencies: dict[str, Any] = {}
    platforms: dict[str, Any] = {}
    extras: dict[str, ExtraSpec] = {}


class CliEntrypoint(BaseModel):
    """The ``[entrypoints.cli]`` table."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    binary: str
    module: str


class McpEntrypoint(BaseModel):
    """The ``[entrypoints.mcp]`` table."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    server_name: str
    binary: str
    module: str
    transport: str
    startup_timeout_seconds: int = 60
    timeout_seconds: int = 300
    tools: list[str] = []


class Entrypoints(BaseModel):
    """The ``[entrypoints]`` table of a tool manifest."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    cli: CliEntrypoint | None = None
    mcp: McpEntrypoint | None = None


class Permissions(BaseModel):
    """The ``[permissions]`` table of a tool manifest."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    network_outbound: list[str]
    filesystem_read: list[str]
    filesystem_write: list[str]
    executes_subprocesses: list[str]
    untrusted_output: bool
    capabilities: list[str]
    secrets_required: list[str] = []
    secrets_optional: list[str] = []
    env_optional: list[str] = []


class Adapters(BaseModel):
    """The ``[adapters]`` table shared by tool and bundle manifests."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    targets: list[str]


class ToolManifest(BaseModel):
    """A parsed and schema-validated ``vitool.toml``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str
    tool: ToolInfo
    author: Author
    runtime: Runtime
    entrypoints: Entrypoints
    permissions: Permissions
    adapters: Adapters
    skills: list[SkillRef] = []


class BundleManifest(BaseModel):
    """A parsed and schema-validated ``bundle.toml``.

    ``skills`` defaults to empty: M3's ``vitools new-bundle`` scaffolds a
    bundle before any skill exists, and ``vitools new-skill --into`` appends
    the first ``[[skills]]`` entry later (see docs/decisions.md).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str
    bundle: BundleInfo
    author: Author
    skills: list[SkillRef] = []
    adapters: Adapters


class MarketplaceInfo(BaseModel):
    """The ``[marketplace]`` table of ``catalog.toml``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    display_name: str
    description: str
    version: str
    repository: str
    enabled_harnesses: list[str]


class OwnerInfo(BaseModel):
    """The ``[owner]`` table of ``catalog.toml``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    url: str | None = None


class CatalogManifest(BaseModel):
    """A parsed and schema-validated ``catalog.toml``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str
    marketplace: MarketplaceInfo
    owner: OwnerInfo


class Unit(BaseModel):
    """A tool or bundle unit discovered in the repository.

    Carries every manifest field the M2 generator needs: identity, adapter
    targets, skills with roles, and (for tools) runtime, entrypoints, and
    permissions including ``env_optional``, timeouts, and ``git_ref``.
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["tool", "bundle"]
    slug: str
    version: str
    display_name: str
    description: str
    adapter_targets: list[str]
    skills: list[SkillRef]
    author: Author
    manifest_path: Path
    package_dir: Path | None = None
    tool_info: ToolInfo | None = None
    bundle_info: BundleInfo | None = None
    runtime: Runtime | None = None
    entrypoints: Entrypoints | None = None
    permissions: Permissions | None = None


# ---------------------------------------------------------------------------
# Bundled schemas
# ---------------------------------------------------------------------------


def bundled_schema_bytes(name: str) -> bytes:
    """Return the raw bytes of a bundled package-data schema copy."""
    if name not in SCHEMA_NAMES:
        raise ValueError(f"unknown bundled schema: {name!r}")
    return resources.files("vitools_core").joinpath("schemas").joinpath(name).read_bytes()


def load_schema(name: str) -> dict[str, Any]:
    """Load a bundled JSON Schema by file name (for example ``vitool.schema.json``)."""
    data: Any = json.loads(bundled_schema_bytes(name).decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"bundled schema {name} is not a JSON object")
    return data


def validate_against_schema(data: object, schema_name: str) -> list[str]:
    """Validate a parsed manifest dict; return a list of human-readable errors."""
    schema = load_schema(schema_name)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(data), key=lambda e: e.json_path)
    return [f"{e.json_path}: {e.message}" for e in errors]


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------


def resolve_root(root: Path | None = None) -> Path:
    """Resolve the repository root (defaults to the current directory)."""
    return (root if root is not None else Path.cwd()).resolve()


def path_stays_inside(base: Path, rel_path: str) -> bool:
    """True when a manifest-declared path is relative, has no ``..`` part, and
    resolves inside ``base`` (symlinks resolved).

    Round-2 M6 review finding: manifest-declared READ paths (the [[skills]]
    ``path`` and the tool ``logo``) were not containment-checked, so a
    resolvable ``../outside`` path passed ``vitools validate`` green while
    ``vitools sync`` vendored files from outside the repository into committed
    generated output (demonstrated live in the M6 session). The rule mirrors
    the yt-md output-path rule (correction 24): relative, no ``..``, contained.
    """
    candidate = Path(rel_path)
    if candidate.is_absolute() or ".." in candidate.parts:
        return False
    try:
        (base / candidate).resolve().relative_to(base.resolve())
    except (OSError, ValueError):
        return False
    return True


def _load_toml(path: Path) -> dict[str, Any]:
    """Parse one TOML file; any read/parse failure is a ManifestError.

    A raw tomllib.TOMLDecodeError (or OSError) must never escape as an
    internal error: every vitools command loads manifests, and a malformed
    file previously crashed them with a traceback (round-2 Task 2, pattern c).
    """
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ManifestError(path, [f"invalid TOML: {exc}"]) from exc
    except OSError as exc:
        raise ManifestError(path, [f"unreadable file: {exc}"]) from exc


def _to_model[ModelT: BaseModel](model: type[ModelT], data: dict[str, Any], path: Path) -> ModelT:
    try:
        return model.model_validate(data)
    except PydanticValidationError as exc:
        errors = [f"{e['loc']}: {e['msg']}" for e in exc.errors()]
        raise ManifestError(path, errors) from exc


def _load_manifest[ModelT: BaseModel](path: Path, schema_name: str, model: type[ModelT]) -> ModelT:
    data = _load_toml(path)
    errors = validate_against_schema(data, schema_name)
    if errors:
        raise ManifestError(path, errors)
    return _to_model(model, data, path)


def load_catalog(root: Path | None = None) -> CatalogManifest:
    """Load and validate the root ``catalog.toml``."""
    path = resolve_root(root) / "catalog.toml"
    return _load_manifest(path, "catalog.schema.json", CatalogManifest)


def load_tool_manifest(path: Path) -> ToolManifest:
    """Load and validate one ``vitool.toml`` file."""
    return _load_manifest(path, "vitool.schema.json", ToolManifest)


def load_bundle_manifest(path: Path) -> BundleManifest:
    """Load and validate one ``bundle.toml`` file."""
    return _load_manifest(path, "bundle.schema.json", BundleManifest)


def iter_tool_manifest_paths(root: Path) -> list[Path]:
    """Return sorted ``packages/*/vitool.toml`` paths under ``root``."""
    packages = root / "packages"
    if not packages.is_dir():
        return []
    return sorted(p for p in packages.glob("*/vitool.toml") if p.is_file())


def iter_bundle_manifest_paths(root: Path) -> list[Path]:
    """Return sorted ``bundles/*/bundle.toml`` paths under ``root``."""
    bundles = root / "bundles"
    if not bundles.is_dir():
        return []
    return sorted(p for p in bundles.glob("*/bundle.toml") if p.is_file())


def load_units(root: Path | None = None) -> tuple[list[Unit], list[ManifestError]]:
    """Load every tool and bundle manifest under ``root``.

    Returns ``(units, errors)`` so callers can report all broken manifests in
    one pass instead of failing on the first.
    """
    resolved = resolve_root(root)
    units: list[Unit] = []
    errors: list[ManifestError] = []
    for path in iter_tool_manifest_paths(resolved):
        try:
            tool_manifest = load_tool_manifest(path)
        except ManifestError as exc:
            errors.append(exc)
            continue
        units.append(
            Unit(
                kind="tool",
                slug=tool_manifest.tool.name,
                version=tool_manifest.tool.version,
                display_name=tool_manifest.tool.display_name,
                description=tool_manifest.tool.description,
                adapter_targets=tool_manifest.adapters.targets,
                skills=tool_manifest.skills,
                author=tool_manifest.author,
                manifest_path=path,
                package_dir=path.parent,
                tool_info=tool_manifest.tool,
                runtime=tool_manifest.runtime,
                entrypoints=tool_manifest.entrypoints,
                permissions=tool_manifest.permissions,
            )
        )
    for path in iter_bundle_manifest_paths(resolved):
        try:
            bundle_manifest = load_bundle_manifest(path)
        except ManifestError as exc:
            errors.append(exc)
            continue
        units.append(
            Unit(
                kind="bundle",
                slug=bundle_manifest.bundle.name,
                version=bundle_manifest.bundle.version,
                display_name=bundle_manifest.bundle.display_name,
                description=bundle_manifest.bundle.description,
                adapter_targets=bundle_manifest.adapters.targets,
                skills=bundle_manifest.skills,
                author=bundle_manifest.author,
                manifest_path=path,
                package_dir=path.parent,
                bundle_info=bundle_manifest.bundle,
            )
        )
    units.sort(key=lambda unit: (unit.kind, unit.slug))
    return units, errors


# ---------------------------------------------------------------------------
# Skill discovery
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SkillDoc:
    """A discovered ``skills/<name>/SKILL.md`` with parsed frontmatter.

    ``error`` is set when the file is structurally unusable (no ``---`` on
    line 1, no closing ``---``, or frontmatter that is not a YAML mapping);
    in that case ``frontmatter`` is ``None`` and body checks are skipped.
    """

    dir_name: str
    path: Path
    raw: bytes
    text: str
    frontmatter: dict[str, Any] | None
    body: str
    body_lines: int
    error: str | None


def _parse_skill_doc(dir_name: str, path: Path) -> SkillDoc:
    raw = path.read_bytes()
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()

    def broken(error: str) -> SkillDoc:
        return SkillDoc(dir_name, path, raw, text, None, "", 0, error)

    if not lines or lines[0].rstrip() != "---":
        return broken("frontmatter must open with '---' on line 1")
    closing = -1
    for index in range(1, len(lines)):
        if lines[index].rstrip() == "---":
            closing = index
            break
    if closing < 0:
        return broken("frontmatter is not closed by a second '---' line")
    try:
        loaded: Any = yaml.safe_load("\n".join(lines[1:closing]))
    except yaml.YAMLError as exc:
        return broken(f"frontmatter is not valid YAML: {exc}")
    if not isinstance(loaded, dict):
        return broken("frontmatter must be a YAML mapping")
    body_lines = lines[closing + 1 :]
    return SkillDoc(
        dir_name=dir_name,
        path=path,
        raw=raw,
        text=text,
        frontmatter=loaded,
        body="\n".join(body_lines),
        body_lines=len(body_lines),
        error=None,
    )


def discover_skills(root: Path | None = None) -> list[SkillDoc]:
    """Discover every ``skills/*/SKILL.md`` under ``root``, sorted by folder name.

    Round-2 M6 review finding: an unreadable skill file or directory (chmod
    000) previously raised a raw ``PermissionError`` out of ``run_validation``,
    crashing ``vitools validate`` with a traceback. Each child is now read
    under an OSError guard: an unreadable entry becomes a SkillDoc whose
    ``error`` field names the problem, which the validator reports as a
    finding like every other structurally unusable skill doc.
    """
    resolved = resolve_root(root)
    skills_dir = resolved / "skills"
    if not skills_dir.is_dir():
        return []
    docs: list[SkillDoc] = []
    for child in sorted(skills_dir.iterdir()):
        try:
            if not child.is_dir() or child.is_symlink():
                continue
            skill_file = child / "SKILL.md"
            if skill_file.is_file():
                docs.append(_parse_skill_doc(child.name, skill_file))
        except OSError as exc:
            docs.append(
                SkillDoc(
                    child.name,
                    child / "SKILL.md",
                    b"",
                    "",
                    None,
                    "",
                    0,
                    f"unreadable skill entry: {exc}",
                )
            )
    return docs
