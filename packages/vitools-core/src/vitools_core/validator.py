"""Repository validation for the ViTools monorepo (M1 rule set).

``run_validation`` walks an explicit repository root and returns a
:class:`ValidationReport` whose findings each name the FILE, the RULE, and
the FIX. Rules:

| Rule | What it checks |
| :-- | :-- |
| ``schema`` | every manifest validates against its JSON Schema |
| ``version-agreement`` | ``vitool.toml`` version equals the package ``pyproject.toml`` version |
| ``package-isolation`` | distributable packages declare no workspace sources |
| ``skill-*`` | SKILL.md frontmatter, size, and (strict) prose rules |
| ``ownership`` | every skill is claimed by exactly one tool or bundle |
| ``symlink`` | no symbolic links anywhere in the tree |
| ``secret`` | no credential patterns in text files |
| ``git-ref`` | ``uvx-git`` tools pin ``<tool>-v<version>`` |
| ``reserved`` | reserved enum values are reported as not implemented yet |
| ``schema-drift`` | bundled schema copies are byte-identical to ``schemas/`` |
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from vitools_core.manifest import (
    SCHEMA_NAMES,
    ManifestError,
    SkillDoc,
    Unit,
    bundled_schema_bytes,
    discover_skills,
    load_catalog,
    load_units,
    path_stays_inside,
    resolve_root,
)

type Severity = Literal["error", "warning"]

SKILL_NAME_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
SECOND_PERSON_RE = re.compile(r"\b(you|your|yours|yourself|yourselves)\b", re.IGNORECASE)

MAX_SKILL_BODY_LINES = 500
MAX_SKILL_BYTES = 24_000
MAX_DESCRIPTION_CHARS = 1024
MAX_SCAN_BYTES = 1_000_000

# Directories that are generated, cached, or vendored rather than authored;
# the symlink and secret scans skip them (see docs/decisions.md).
SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        "node_modules",
        "dist",
        "build",
    }
)

# Extensions treated as binary by the secret scanner.
BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".ico",
        ".webp",
        ".wav",
        ".mp3",
        ".mp4",
        ".zip",
        ".gz",
        ".whl",
        ".pyc",
    }
)

# Credential patterns. Each requires a substantial token body so that prose
# mentions of a prefix (for example in docs) do not match.
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("github-fine-grained-pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("api-key", re.compile(r"\bsk-[A-Za-z0-9]{20,}")),
    ("openai-project-key", re.compile(r"\bsk-proj-[A-Za-z0-9_-]{16,}")),
    ("anthropic-api-key", re.compile(r"\bsk-ant-api03-[A-Za-z0-9_-]{16,}")),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("private-key-block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("password-assignment", re.compile(r"password\s*[:=]\s*[\"'][^\"'\n]{6,}[\"']", re.IGNORECASE)),
    (
        "token-assignment",
        re.compile(r"\b[A-Za-z_]*token\s*[:=]\s*[\"'][^\"'\n]{6,}[\"']", re.IGNORECASE),
    ),
)

# Narrow allow-list for the secret scanner: (repo-relative path, pattern name)
# pairs that are exempt. "*" exempts every pattern for that one file. Each
# entry exists only because the file defines the patterns themselves; keep
# this list as small as possible (see docs/decisions.md). The scanner's own
# source (validator.py) self-matches ZERO patterns, so it needs no exemption —
# a real token pasted into it would be caught like anywhere else.
SECRET_ALLOWLIST: tuple[tuple[str, str], ...] = ()

RESERVED_LANGUAGES: frozenset[str] = frozenset({"node", "rust"})
RESERVED_LAUNCH_STRATEGIES: frozenset[str] = frozenset({"uvx-pypi", "npx"})
RESERVED_TRANSPORTS: frozenset[str] = frozenset({"streamable-http"})


@dataclass(frozen=True)
class Finding:
    """A single validation finding: severity, rule, file, message, and fix."""

    severity: Severity
    rule: str
    path: str
    message: str
    fix: str

    def format(self) -> str:
        """Render the finding as one line naming file, rule, and fix."""
        return (
            f"{self.severity.upper()} [{self.rule}] {self.path}: {self.message} (fix: {self.fix})"
        )


@dataclass
class ValidationReport:
    """The result of one validation run."""

    root: Path
    strict: bool
    findings: list[Finding] = field(default_factory=list)
    units: list[Unit] = field(default_factory=list)
    skills: list[SkillDoc] = field(default_factory=list)

    @property
    def errors(self) -> list[Finding]:
        """Findings with error severity."""
        return [f for f in self.findings if f.severity == "error"]

    @property
    def warnings(self) -> list[Finding]:
        """Findings with warning severity."""
        return [f for f in self.findings if f.severity == "warning"]

    @property
    def ok(self) -> bool:
        """True when the run produced no error-severity findings."""
        return not self.errors


def _rel(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()  # stable across OSes
    except ValueError:
        return path.as_posix()


def _load_pyproject(
    pyproject: Path, rel: str, rule: str, report: ValidationReport
) -> dict[str, Any] | None:
    """Parse one pyproject.toml; a read/parse failure is a FINDING, never a crash.

    Round-2 M6 review finding: the direct ``tomllib.load`` calls in
    ``_check_versions``/``_check_package_isolation`` previously let a raw
    ``TOMLDecodeError`` (or ``OSError``) escape ``run_validation``, crashing
    ``vitools validate`` with a traceback instead of a clean finding — the same
    class round-2 Task 2 (pattern c) fixed for manifest loading in
    ``manifest._load_toml``. Each check reports the failure under its own rule.
    """
    try:
        with pyproject.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        report.findings.append(
            Finding(
                "error",
                rule,
                rel,
                f"pyproject.toml does not parse: {exc}",
                "fix the TOML syntax so the file parses, then re-run validate",
            )
        )
    except OSError as exc:
        report.findings.append(
            Finding(
                "error",
                rule,
                rel,
                f"pyproject.toml is unreadable: {exc}",
                "fix the file permissions so the file can be read",
            )
        )
    return None


def _walk(root: Path) -> Iterator[Path]:
    """Yield every entry under ``root`` without following symlinks.

    Skips generated, cached, and vendored directories listed in
    :data:`SKIP_DIRS` (plus ``*.egg-info``).
    """
    stack: list[Path] = [root]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            yield entry
            if entry.is_symlink():
                continue
            if (
                entry.is_dir()
                and entry.name not in SKIP_DIRS
                and not entry.name.endswith(".egg-info")
            ):
                stack.append(entry)


def _is_allowlisted(rel_path: str, pattern_name: str) -> bool:
    return any(rel_path == path and name in ("*", pattern_name) for path, name in SECRET_ALLOWLIST)


def run_validation(root: Path | None = None, *, strict: bool = False) -> ValidationReport:
    """Run every M1 validation rule against ``root`` and return the report.

    Round-2 M6 review finding: an I/O error inside any check (an unreadable
    SKILL.md, an unlistable directory, a malformed pyproject.toml) previously
    escaped as a raw traceback, crashing ``vitools validate`` and ``vitools
    check`` with a stack trace instead of a finding. Every check now runs
    under an OSError guard that converts the failure into an error finding
    naming the rule, so validate reports findings instead of crashing. Point
    guards inside the checks (``_load_pyproject``, the skill-doc read, the
    ownership existence check) still give the precise per-file finding when
    they can; this guard is the safety net for every other stat/read.
    """
    resolved = resolve_root(root)
    report = ValidationReport(root=resolved, strict=strict)

    def guarded(rule: str, check: Callable[[], None]) -> None:
        """Run one check; an I/O error becomes a finding, never a crash."""
        try:
            check()
        except OSError as exc:
            report.findings.append(
                Finding(
                    "error",
                    rule,
                    "<root>",
                    f"check could not complete (unreadable file or directory): {exc}",
                    "fix the file permissions or path, then re-run validate",
                )
            )

    guarded("schema", lambda: _check_catalog(resolved, report))

    units: list[Unit] = []
    load_errors: list[ManifestError] = []

    def load() -> None:
        nonlocal units, load_errors
        units, load_errors = load_units(resolved)

    guarded("schema", load)
    report.units = units
    for error in load_errors:
        report.findings.append(
            Finding(
                "error",
                "schema",
                _rel(resolved, error.path),
                "manifest does not validate: " + "; ".join(error.errors),
                "fix the manifest so it validates against its JSON Schema",
            )
        )

    skills: list[SkillDoc] = []

    def discover() -> None:
        nonlocal skills
        skills = discover_skills(resolved)

    guarded("skill-frontmatter", discover)
    report.skills = skills

    guarded("version-agreement", lambda: _check_versions(resolved, report))
    guarded("package-isolation", lambda: _check_package_isolation(resolved, report))
    guarded("skill-frontmatter", lambda: _check_skills(resolved, report, strict))
    guarded("ownership", lambda: _check_ownership(resolved, report))
    guarded("symlink", lambda: _check_symlinks(resolved, report))
    guarded("secret", lambda: _check_secrets(resolved, report))
    guarded("git-ref", lambda: _check_git_refs(resolved, report))
    guarded("reserved", lambda: _check_reserved(resolved, report, strict))
    guarded("schema-drift", lambda: _check_schema_drift(resolved, report))
    return report


def _check_catalog(root: Path, report: ValidationReport) -> None:
    path = root / "catalog.toml"
    if not path.is_file():
        report.findings.append(
            Finding(
                "error",
                "schema",
                "catalog.toml",
                "catalog.toml is missing",
                "create the authored root catalog.toml (see schemas/catalog.schema.json)",
            )
        )
        return
    try:
        load_catalog(root)
    except ManifestError as exc:
        report.findings.append(
            Finding(
                "error",
                "schema",
                _rel(root, exc.path),
                "catalog.toml does not validate: " + "; ".join(exc.errors),
                "fix catalog.toml so it validates against schemas/catalog.schema.json",
            )
        )


def _check_versions(root: Path, report: ValidationReport) -> None:
    for unit in report.units:
        if unit.kind != "tool" or unit.package_dir is None:
            continue
        pyproject = unit.package_dir / "pyproject.toml"
        rel = _rel(root, pyproject)
        if not pyproject.is_file():
            report.findings.append(
                Finding(
                    "error",
                    "version-agreement",
                    rel,
                    f"tool {unit.slug!r} has no pyproject.toml next to its vitool.toml",
                    "add packages/<tool>/pyproject.toml with a [project] version",
                )
            )
            continue
        data = _load_pyproject(pyproject, rel, "version-agreement", report)
        if data is None:
            continue
        project = data.get("project")
        version = project.get("version") if isinstance(project, dict) else None
        if not isinstance(version, str):
            report.findings.append(
                Finding(
                    "error",
                    "version-agreement",
                    rel,
                    f"pyproject.toml for tool {unit.slug!r} has no project.version",
                    "set [project] version to the same semver as vitool.toml",
                )
            )
            continue
        if version != unit.version:
            report.findings.append(
                Finding(
                    "error",
                    "version-agreement",
                    rel,
                    f"project.version {version!r} does not match "
                    f"vitool.toml tool.version {unit.version!r}",
                    "set both versions to the same semver value",
                )
            )


def _check_package_isolation(root: Path, report: ValidationReport) -> None:
    packages = root / "packages"
    if not packages.is_dir():
        return
    for pyproject in sorted(packages.glob("*/pyproject.toml")):
        if pyproject.parent.name == "vitools-core":
            # The maintainer CLI is a workspace member and may use workspace
            # sources; every other package must stay PyPI-resolvable.
            continue
        data = _load_pyproject(pyproject, _rel(root, pyproject), "package-isolation", report)
        if data is None:
            continue
        tool_table = data.get("tool")
        uv_table = tool_table.get("uv") if isinstance(tool_table, dict) else None
        sources = uv_table.get("sources") if isinstance(uv_table, dict) else None
        if not isinstance(sources, dict):
            continue
        for dependency, source in sorted(sources.items()):
            if isinstance(source, dict) and source.get("workspace") is True:
                report.findings.append(
                    Finding(
                        "error",
                        "package-isolation",
                        _rel(root, pyproject),
                        f"dependency {dependency!r} uses a workspace source (workspace = true)",
                        "distributable packages must declare PyPI-resolvable "
                        "dependencies only (standalone package isolation rule)",
                    )
                )


def _check_skills(root: Path, report: ValidationReport, strict: bool) -> None:
    for doc in report.skills:
        rel = _rel(root, doc.path)
        if doc.error is not None:
            # Round-2 M6: an unreadable file needs a permissions fix, not the
            # frontmatter-shape hint (which fits structural errors only).
            fix = (
                "fix the file permissions so the skill doc can be read"
                if doc.error.startswith("unreadable")
                else "open the file with '---' on line 1 and close the frontmatter "
                "with a second '---' line containing a YAML mapping"
            )
            report.findings.append(
                Finding(
                    "error",
                    "skill-frontmatter",
                    rel,
                    doc.error,
                    fix,
                )
            )
            continue
        frontmatter = doc.frontmatter or {}
        name = frontmatter.get("name")
        name_ok = (
            isinstance(name, str)
            and name == doc.dir_name
            and SKILL_NAME_RE.fullmatch(name) is not None
            and len(name) <= 64
        )
        if not name_ok:
            report.findings.append(
                Finding(
                    "error",
                    "skill-name",
                    rel,
                    f"frontmatter name {name!r} must equal the parent folder "
                    f"{doc.dir_name!r} and match ^[a-z0-9]+(-[a-z0-9]+)*$ (1-64 chars)",
                    "rename the folder or fix the frontmatter name to match",
                )
            )
        if "version" in frontmatter:
            report.findings.append(
                Finding(
                    "error",
                    "skill-version",
                    rel,
                    "top-level 'version' key is not allowed in SKILL.md frontmatter",
                    "move the version into metadata.version or the owning manifest",
                )
            )
        description = frontmatter.get("description")
        if not isinstance(description, str) or not 1 <= len(description) <= MAX_DESCRIPTION_CHARS:
            report.findings.append(
                Finding(
                    "error",
                    "skill-description",
                    rel,
                    "frontmatter description must be a string of 1-1024 characters",
                    "add a third-person description stating what the skill does "
                    "and when to trigger it",
                )
            )
        if doc.body_lines > MAX_SKILL_BODY_LINES:
            report.findings.append(
                Finding(
                    "error",
                    "skill-body-lines",
                    rel,
                    f"body is {doc.body_lines} lines (max {MAX_SKILL_BODY_LINES})",
                    "move detail into references/ and keep the body under 500 lines",
                )
            )
        if len(doc.raw) > MAX_SKILL_BYTES:
            report.findings.append(
                Finding(
                    "error",
                    "skill-file-size",
                    rel,
                    f"file is {len(doc.raw)} bytes (max {MAX_SKILL_BYTES})",
                    "trim the skill; strict harnesses truncate SKILL.md at 24,000 bytes",
                )
            )
        if strict:
            _check_second_person(doc, rel, description, report)


def _check_second_person(
    doc: SkillDoc,
    rel: str,
    description: object,
    report: ValidationReport,
) -> None:
    texts: list[tuple[str, str]] = [("body", doc.body)]
    if isinstance(description, str):
        texts.append(("description", description))
    for label, text in texts:
        match = SECOND_PERSON_RE.search(text)
        if match is not None:
            report.findings.append(
                Finding(
                    "error",
                    "skill-second-person",
                    rel,
                    f"second-person pronoun {match.group(0)!r} in {label} (strict mode)",
                    "rewrite in objective third-person or imperative prose",
                )
            )


def _check_ownership(root: Path, report: ValidationReport) -> None:
    claims: dict[str, list[tuple[str, str]]] = {}
    seen_slugs: dict[str, str] = {}
    for unit in report.units:
        rel = _rel(root, unit.manifest_path)
        previous_kind = seen_slugs.get(unit.slug)
        if previous_kind is not None and previous_kind != unit.kind:
            report.findings.append(
                Finding(
                    "error",
                    "ownership",
                    rel,
                    f"slug {unit.slug!r} is used by both a {previous_kind} and a {unit.kind}",
                    "rename one of the units so tool and bundle slugs are unique",
                )
            )
        elif previous_kind is not None:
            report.findings.append(
                Finding(
                    "error",
                    "ownership",
                    rel,
                    f"slug {unit.slug!r} is used by more than one {unit.kind}",
                    "give every unit a unique slug",
                )
            )
        else:
            seen_slugs[unit.slug] = unit.kind
        for ref in unit.skills:
            claims.setdefault(ref.name, []).append((unit.slug, unit.kind))
            if not path_stays_inside(root, ref.path):
                # Round-2 M6 review finding: a resolvable '../outside' claim
                # passed validate green while sync vendored outside files.
                report.findings.append(
                    Finding(
                        "error",
                        "ownership",
                        rel,
                        f"skill {ref.name!r} claims path {ref.path!r} which escapes the "
                        "repository (skill paths must be relative, contain no '..', "
                        "and stay inside the repo)",
                        "fix the [[skills]] path to a skill folder inside the repository",
                    )
                )
                continue
            skill_dir = root / ref.path
            try:
                claim_exists = skill_dir.is_dir() and (skill_dir / "SKILL.md").is_file()
            except OSError as exc:
                # Round-2 M6: an unstat-able claimed path is a finding, not a
                # crash (the per-check guard in run_validation is the net).
                report.findings.append(
                    Finding(
                        "error",
                        "ownership",
                        rel,
                        f"skill {ref.name!r} claims path {ref.path!r} which cannot be "
                        f"checked (unreadable): {exc}",
                        "fix the permissions or the [[skills]] path",
                    )
                )
                continue
            if not claim_exists:
                report.findings.append(
                    Finding(
                        "error",
                        "ownership",
                        rel,
                        f"skill {ref.name!r} claims path {ref.path!r} "
                        "which does not exist or has no SKILL.md",
                        "fix the [[skills]] path or create the skill directory",
                    )
                )
    for name, claimants in sorted(claims.items()):
        if len(claimants) > 1:
            who = ", ".join(f"{slug} ({kind})" for slug, kind in claimants)
            report.findings.append(
                Finding(
                    "error",
                    "ownership",
                    "<root>",
                    f"skill {name!r} is claimed more than once: {who}",
                    "each skill must belong to exactly one tool or bundle",
                )
            )
    for doc in report.skills:
        if doc.dir_name not in claims:
            report.findings.append(
                Finding(
                    "error",
                    "ownership",
                    _rel(root, doc.path),
                    f"skill {doc.dir_name!r} is not claimed by any tool or bundle",
                    "add a [[skills]] entry to the owning vitool.toml or bundle.toml",
                )
            )


def _check_symlinks(root: Path, report: ValidationReport) -> None:
    for entry in _walk(root):
        if entry.is_symlink():
            report.findings.append(
                Finding(
                    "error",
                    "symlink",
                    _rel(root, entry),
                    "symbolic link found; ViTools vendors byte-verified file copies",
                    "replace the symlink with a real file copy",
                )
            )


def _check_secrets(root: Path, report: ValidationReport) -> None:
    for entry in _walk(root):
        if entry.is_symlink() or not entry.is_file():
            continue
        if entry.suffix.lower() in BINARY_EXTENSIONS:
            continue
        rel = _rel(root, entry)
        try:
            if entry.stat().st_size > MAX_SCAN_BYTES:
                continue
            text = entry.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for pattern_name, pattern in SECRET_PATTERNS:
            if _is_allowlisted(rel, pattern_name):
                continue
            match = pattern.search(text)
            if match is not None:
                line = text.count("\n", 0, match.start()) + 1
                report.findings.append(
                    Finding(
                        "error",
                        "secret",
                        rel,
                        f"possible {pattern_name} credential on line {line}",
                        "remove the credential, rotate it, and read it from an "
                        "environment variable instead",
                    )
                )


def _check_git_refs(root: Path, report: ValidationReport) -> None:
    for unit in report.units:
        if unit.kind != "tool" or unit.runtime is None:
            continue
        if unit.runtime.launch_strategy != "uvx-git":
            continue
        expected = f"{unit.slug}-v{unit.version}"
        actual = unit.runtime.git_ref
        if actual != expected:
            report.findings.append(
                Finding(
                    "error",
                    "git-ref",
                    _rel(root, unit.manifest_path),
                    f"runtime.git_ref {actual!r} must equal {expected!r} "
                    "for launch_strategy 'uvx-git'",
                    f'set git_ref = "{expected}" in the [runtime] table',
                )
            )


def _check_reserved(root: Path, report: ValidationReport, strict: bool) -> None:
    severity: Severity = "error" if strict else "warning"
    for unit in report.units:
        if unit.kind != "tool" or unit.runtime is None:
            continue
        rel = _rel(root, unit.manifest_path)
        runtime = unit.runtime
        if runtime.language in RESERVED_LANGUAGES:
            report.findings.append(
                Finding(
                    severity,
                    "reserved",
                    rel,
                    f"runtime.language {runtime.language!r} is reserved, not implemented yet",
                    'use language = "python" (bundles cover skills-only units)',
                )
            )
        if runtime.launch_strategy in RESERVED_LAUNCH_STRATEGIES:
            report.findings.append(
                Finding(
                    severity,
                    "reserved",
                    rel,
                    f"runtime.launch_strategy {runtime.launch_strategy!r} "
                    "is reserved, not implemented yet",
                    'use launch_strategy = "uvx-git" or "local-uv"',
                )
            )
        mcp = unit.entrypoints.mcp if unit.entrypoints is not None else None
        if mcp is not None and mcp.transport in RESERVED_TRANSPORTS:
            report.findings.append(
                Finding(
                    severity,
                    "reserved",
                    rel,
                    f"entrypoints.mcp.transport {mcp.transport!r} is reserved, not implemented yet",
                    'use transport = "stdio"',
                )
            )


def _check_schema_drift(root: Path, report: ValidationReport) -> None:
    for name in SCHEMA_NAMES:
        root_path = root / "schemas" / name
        rel = _rel(root, root_path)
        if not root_path.is_file():
            report.findings.append(
                Finding(
                    "error",
                    "schema-drift",
                    rel,
                    "root schema copy is missing",
                    "restore schemas/"
                    + name
                    + " so it is byte-identical to the bundled package-data copy",
                )
            )
            continue
        if root_path.read_bytes() != bundled_schema_bytes(name):
            report.findings.append(
                Finding(
                    "error",
                    "schema-drift",
                    rel,
                    "root schema copy differs from the bundled package-data copy",
                    "make schemas/"
                    + name
                    + " byte-identical to the bundled copy (vitools sync owns "
                    "refreshing it from M2)",
                )
            )
