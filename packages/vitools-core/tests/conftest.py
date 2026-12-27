"""Shared helpers: programmatic fixture trees for the vitools-core tests.

Every helper writes into an explicit root (pytest ``tmp_path``), so tests never
touch the real repository. ``make_valid_repo`` builds a tree that passes every
M1 validation rule; tests then mutate exactly one thing.
"""

from __future__ import annotations

from pathlib import Path

from vitools_core.manifest import SCHEMA_NAMES, bundled_schema_bytes

CATALOG_TOML = """schema_version = "1.0"

[marketplace]
name = "vitools"
display_name = "ViTools"
description = "Multi-harness agent plugins, MCP servers, and portable Agent Skills."
version = "0.1.0"
repository = "https://example.com/repo"
enabled_harnesses = [
  "claude-code",
  "codex",
  "cursor",
  "mistral-vibe",
  "antigravity",
  "opencode",
  "agent-plugins",
  "skills-sh",
]

[owner]
name = "ViTools Tests"
url = "https://example.com"
"""

DEFAULT_DESCRIPTION = (
    "Provides the {name} workflow for the ViTools test suite. "
    "Trigger it when a test needs a valid skill fixture."
)

DEFAULT_BODY = "# Demo Skill\n\nObjective third-person body text for the fixture skill.\n"

# The skill claim used by make_valid_repo; tests that rewrite the tool
# manifest pass this back in so the claim (and ownership) stays intact.
DEMO_SKILL_CLAIM: list[tuple[str, str, str]] = [("demo-skill", "skills/demo-skill", "tool-usage")]


def write_file(path: Path, content: str) -> Path:
    """Write ``content`` to ``path``, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def copy_schemas(root: Path) -> None:
    """Copy the bundled package-data schemas into ``root/schemas/``."""
    for name in SCHEMA_NAMES:
        target = root / "schemas" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(bundled_schema_bytes(name))


def make_base(root: Path) -> Path:
    """Create the catalog and schema copies every fixture repo needs."""
    write_file(root / "catalog.toml", CATALOG_TOML)
    copy_schemas(root)
    return root


def tool_toml(
    slug: str,
    version: str,
    *,
    dir_name: str | None = None,
    language: str = "python",
    launch_strategy: str = "uvx-git",
    transport: str = "stdio",
    git_ref: str | None = None,
    skills: list[tuple[str, str, str]] | None = None,
) -> str:
    """Build a valid vitool.toml for ``slug`` (override fields via kwargs)."""
    package_dir = f"packages/{dir_name or slug}"
    ref = git_ref if git_ref is not None else f"{slug}-v{version}"
    skill_entries = skills if skills is not None else []
    skills_toml = "".join(
        f'\n[[skills]]\nname = "{name}"\npath = "{path}"\nrole = "{role}"\n'
        for name, path, role in skill_entries
    )
    return f"""schema_version = "1.0"

[tool]
name = "{slug}"
display_name = "Demo Tool"
version = "{version}"
short_description = "Demonstrates the tool manifest contract"
description = "A demonstration tool used by the vitools-core test suite."
license = "MIT"
category = "Developer Tools"
keywords = ["demo", "test"]

[author]
name = "ViTools Tests"

[runtime]
language = "{language}"
requires_python = ">=3.12"
package_name = "vitools-{slug}"
package_dir = "{package_dir}"
launch_strategy = "{launch_strategy}"
git_repo = "https://example.com/repo.git"
git_ref = "{ref}"

[entrypoints.cli]
binary = "{slug}"
module = "demo_tool.cli:main"

[entrypoints.mcp]
server_name = "{slug}"
binary = "{slug}-mcp"
module = "demo_tool.mcp_server:main"
transport = "{transport}"
startup_timeout_seconds = 60
timeout_seconds = 300
tools = ["demo_run"]

[permissions]
network_outbound = ["example.com"]
filesystem_read = ["workspace"]
filesystem_write = ["workspace_output_dir"]
executes_subprocesses = []
secrets_required = []
secrets_optional = []
env_optional = ["DEMO_WORKSPACE"]
untrusted_output = true
capabilities = ["Read", "Write"]
{skills_toml}
[adapters]
targets = [
  "claude-code", "codex", "cursor", "mistral-vibe",
  "antigravity", "opencode", "agent-plugins", "skills-sh",
]
"""


def pyproject_toml(slug: str, version: str, extra: str = "") -> str:
    """Build a minimal pyproject.toml for a tool package."""
    return f'[project]\nname = "vitools-{slug}"\nversion = "{version}"\n{extra}'


def make_tool(
    root: Path,
    slug: str = "demo-tool",
    version: str = "0.1.0",
    *,
    dir_name: str | None = None,
    manifest: str | None = None,
    pyproject_version: str | None = None,
    pyproject_extra: str = "",
    write_pyproject: bool = True,
    **manifest_kwargs: object,
) -> Path:
    """Create ``packages/<dir>/vitool.toml`` (plus pyproject.toml); return the manifest path."""
    package = root / "packages" / (dir_name or slug)
    manifest_text = (
        manifest
        if manifest is not None
        else tool_toml(slug, version, dir_name=dir_name, **manifest_kwargs)
    )  # type: ignore[arg-type]
    manifest_path = write_file(package / "vitool.toml", manifest_text)
    if write_pyproject:
        version_text = pyproject_version if pyproject_version is not None else version
        write_file(package / "pyproject.toml", pyproject_toml(slug, version_text, pyproject_extra))
    return manifest_path


def bundle_toml(
    slug: str,
    version: str,
    *,
    skills: list[tuple[str, str, str]] | None = None,
) -> str:
    """Build a valid bundle.toml for ``slug``."""
    skill_entries = (
        skills
        if skills is not None
        else [("bundle-skill", "skills/bundle-skill", "meta-authoring")]
    )
    skills_toml = "".join(
        f'\n[[skills]]\nname = "{name}"\npath = "{path}"\nrole = "{role}"\n'
        for name, path, role in skill_entries
    )
    return f"""schema_version = "1.0"

[bundle]
name = "{slug}"
display_name = "Demo Bundle"
version = "{version}"
short_description = "Demonstrates the bundle manifest contract"
description = "A demonstration skills-only bundle used by the vitools-core test suite."
license = "MIT"
category = "Meta"
keywords = ["demo"]

[author]
name = "ViTools Tests"
{skills_toml}
[adapters]
targets = ["claude-code", "agent-plugins", "skills-sh"]
"""


def make_bundle(
    root: Path,
    slug: str = "demo-bundle",
    version: str = "0.1.0",
    *,
    dir_name: str | None = None,
    manifest: str | None = None,
    **manifest_kwargs: object,
) -> Path:
    """Create ``bundles/<dir>/bundle.toml``; return the manifest path."""
    bundle_dir = root / "bundles" / (dir_name or slug)
    manifest_text = (
        manifest if manifest is not None else bundle_toml(slug, version, **manifest_kwargs)
    )  # type: ignore[arg-type]
    return write_file(bundle_dir / "bundle.toml", manifest_text)


def skill_markdown(
    name: str,
    *,
    description: str | None = None,
    body: str | None = None,
    extra_frontmatter: str = "",
) -> str:
    """Build a valid SKILL.md for ``name``."""
    text = description if description is not None else DEFAULT_DESCRIPTION.format(name=name)
    body_text = body if body is not None else DEFAULT_BODY
    return f"---\nname: {name}\ndescription: {text}\n{extra_frontmatter}---\n{body_text}"


def make_skill(
    root: Path,
    name: str = "demo-skill",
    *,
    content: str | None = None,
    **markdown_kwargs: object,
) -> Path:
    """Create ``skills/<name>/SKILL.md``; return the SKILL.md path."""
    text = content if content is not None else skill_markdown(name, **markdown_kwargs)  # type: ignore[arg-type]
    return write_file(root / "skills" / name / "SKILL.md", text)


def make_valid_repo(root: Path) -> Path:
    """Build a repo that passes every M1 rule: catalog, schemas, one tool, one skill."""
    make_base(root)
    make_skill(root, "demo-skill")
    make_tool(root, "demo-tool", skills=list(DEMO_SKILL_CLAIM))
    return root
