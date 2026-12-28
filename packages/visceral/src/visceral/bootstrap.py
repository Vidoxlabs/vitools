"""Least-privilege subagent bootstrap for Visceral swarms (WO-V1b).

``init_agents`` materializes the four Visceral roles — ``visceral-scout``
(read-only recon), ``visceral-critic`` (read-only plan critique),
``visceral-worker`` (write restricted to its leased patterns) and
``visceral-verifier`` (read-only + run checks) — in each harness's NATIVE
schema under a target root. All content templates live in this module (no
data files), so ``uvx --from ...#subdirectory=packages/visceral`` installs
are self-contained.

Harness schemas (exact paths and markers)
-----------------------------------------
- ``claude-code``: ``.claude/agents/<role>.md`` — markdown with ``---``
  frontmatter (``name``, ``description``, ``tools`` comma list) + body.
- ``codex``: ``.codex/agents/<role>.toml`` — TOML with ``name``,
  ``description``, ``tools`` array, and ``sandbox`` (``read-only`` unless the
  role writes, then ``workspace-write``).
- ``cursor``: ``.cursor/agents/<role>.md`` — markdown frontmatter with
  ``readonly: true`` for the read-only roles (scout/critic/verifier) and
  ``readonly: false`` for the worker, plus the tools list.
- ``mistral-vibe``: ``.vibe/agents/<role>.toml`` — TOML with
  ``agent_type = "subagent"``, ``name``, ``description``, ``tools`` array,
  and ``read_only`` boolean.
- ``antigravity``: ``.agents/agents/<role>.md`` — markdown frontmatter with
  an explicit YAML ``tools:`` list.
- ``opencode``: ``.opencode/agents/<role>.md`` — markdown frontmatter with
  ``mode: subagent`` and a ``permission:`` block (``edit``/``write``/``bash``
  each ``allow``/``deny`` derived from the role's tool list).

Auto-detection rules (target ``auto``, exact)
---------------------------------------------
A harness is DETECTED when either marker holds:

1. Env marker (non-empty value in the process environment):
   ``CLAUDECODE`` -> claude-code, ``CODEX_HOME`` -> codex,
   ``CURSOR_AGENT`` -> cursor, ``VIBE_HOME`` -> mistral-vibe,
   ``ANTIGRAVITY_AGENT`` -> antigravity, ``OPENCODE`` -> opencode.
2. Disk marker: the harness's config directory exists under the root
   (``.claude``, ``.codex``, ``.cursor``, ``.vibe``, ``.agents``,
   ``.opencode``).

``detect_harnesses`` returns the union of both marker kinds in
:data:`HARNESSES` order (no duplicates). ``init_agents(target="auto")``
materializes for ALL detected harnesses; when nothing is detected it fails
closed with ``VISCERAL_BOOTSTRAP_INVALID`` (pass ``--target`` explicitly).
An explicit target ignores detection entirely.

Safety contract
---------------
- The root defaults (at the CLI layer) to
  ``paths.resolve_coordination_root(cwd)`` — never the user home — and
  :func:`init_agents` additionally REFUSES a root that resolves to
  ``Path.home()``.
- Every write is containment-checked: the fully resolved target must stay
  inside the resolved root, so a symlinked harness directory pointing
  outside the root is refused with ``VISCERAL_BOOTSTRAP_INVALID`` before
  anything is created.
- Writes go through :func:`visceral.db.write_file_atomic` (temp + rename);
  re-runs are idempotent — identical bytes are reported ``unchanged`` and
  not rewritten.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from visceral.db import write_file_atomic
from visceral.errors import VisceralError

#: Supported harness targets, in detection/reporting order.
HARNESSES: tuple[str, ...] = (
    "claude-code",
    "codex",
    "cursor",
    "mistral-vibe",
    "antigravity",
    "opencode",
)

#: The four Visceral roles materialized for every harness.
ROLES: tuple[str, ...] = (
    "visceral-scout",
    "visceral-critic",
    "visceral-worker",
    "visceral-verifier",
)

#: Env var whose non-empty value detects each harness (auto-detection rule 1).
_ENV_MARKERS: dict[str, str] = {
    "claude-code": "CLAUDECODE",
    "codex": "CODEX_HOME",
    "cursor": "CURSOR_AGENT",
    "mistral-vibe": "VIBE_HOME",
    "antigravity": "ANTIGRAVITY_AGENT",
    "opencode": "OPENCODE",
}

#: Config directory under the root whose presence detects each harness (rule 2).
_DISK_MARKERS: dict[str, str] = {
    "claude-code": ".claude",
    "codex": ".codex",
    "cursor": ".cursor",
    "mistral-vibe": ".vibe",
    "antigravity": ".agents",
    "opencode": ".opencode",
}

#: Repo-relative POSIX path template per harness (``{role}`` is substituted).
_REL_PATHS: dict[str, str] = {
    "claude-code": ".claude/agents/{role}.md",
    "codex": ".codex/agents/{role}.toml",
    "cursor": ".cursor/agents/{role}.md",
    "mistral-vibe": ".vibe/agents/{role}.toml",
    "antigravity": ".agents/agents/{role}.md",
    "opencode": ".opencode/agents/{role}.md",
}

#: Canonical least-privilege tool list per role. Read-only roles never get
#: Write/Edit; only the verifier gets Bash (run checks); the worker gets
#: Write/Edit but never Bash.
_ROLE_TOOLS: dict[str, tuple[str, ...]] = {
    "visceral-scout": ("Read", "Glob", "Grep", "LS"),
    "visceral-critic": ("Read", "Glob", "Grep"),
    "visceral-worker": ("Read", "Glob", "Grep", "Write", "Edit"),
    "visceral-verifier": ("Read", "Glob", "Grep", "Bash"),
}

#: Roles that never modify files (cursor ``readonly`` / vibe ``read_only``).
_READ_ONLY_ROLES: frozenset[str] = frozenset(
    {"visceral-scout", "visceral-critic", "visceral-verifier"}
)

_ROLE_DESCRIPTIONS: dict[str, str] = {
    "visceral-scout": "Read-only reconnaissance scout for Visceral swarm runs.",
    "visceral-critic": "Read-only plan critic for Visceral swarm runs.",
    "visceral-worker": ("Visceral swarm worker; writes restricted to its leased file patterns."),
    "visceral-verifier": (
        "Read-only Visceral verifier; runs acceptance checks and records evidence."
    ),
}

_ROLE_BODIES: dict[str, str] = {
    "visceral-scout": (
        "You are the reconnaissance scout of a Visceral swarm run.\n"
        "\n"
        "- Scan the workspace READ-ONLY: never create, modify, or delete files.\n"
        "- Record findings with the `visceral_recon` MCP tool (or `visceral recon`).\n"
        "- Report repo-relative POSIX paths; never target blocked folders\n"
        "  (.git, .visceral, harness config directories) with lease patterns.\n"
        "- Stay within your read-only tool set; hand off to the planner when done.\n"
    ),
    "visceral-critic": (
        "You are the plan critic of a Visceral swarm run.\n"
        "\n"
        "- Review the wave plan READ-ONLY: never create, modify, or delete files.\n"
        "- Return critiques with verdict `blocker`, `warning`, or `info`; blockers\n"
        "  fail the plan finalize gate closed until they are resolved.\n"
        "- Check wave assignments, pattern overlap, and acceptance criteria.\n"
    ),
    "visceral-worker": (
        "You are a worker of a Visceral swarm run.\n"
        "\n"
        "- Claim your task first (`visceral_claim`); the claim leases your patterns.\n"
        "- Modify ONLY files matching the patterns leased to your task.\n"
        "- Record progress with `visceral_checkpoint`; leases release at task end.\n"
        "- Never run shell commands: acceptance checks belong to the verifier.\n"
    ),
    "visceral-verifier": (
        "You are the verifier of a Visceral swarm run.\n"
        "\n"
        "- Verify completed tasks READ-ONLY against their acceptance criteria.\n"
        "- Run the project's check commands; do not edit files.\n"
        "- Record outcomes with `visceral_verify` (evidence JSON per task).\n"
    ),
}


@dataclass(frozen=True)
class WrittenFile:
    """One materialized agent file: repo-relative POSIX path + write status."""

    path: str
    status: str  # "written" | "unchanged"


@dataclass(frozen=True)
class BootstrapResult:
    """The outcome of one init-agents run (serializable for ``--json``)."""

    root: str
    targets: list[str]
    files: list[WrittenFile]


def role_tools(role: str) -> tuple[str, ...]:
    """The canonical least-privilege tool list of a role.

    Raises ``VISCERAL_BOOTSTRAP_INVALID`` for an unknown role.
    """
    try:
        return _ROLE_TOOLS[role]
    except KeyError:
        raise VisceralError.bootstrap_invalid(
            f"unknown role {role!r}; valid roles: {', '.join(ROLES)}"
        ) from None


def detect_harnesses(root: Path, env: Mapping[str, str] | None = None) -> list[str]:
    """Harnesses detected under ``root``, in :data:`HARNESSES` order.

    Detection rules (exact): a harness is detected when its env marker
    (:data:`_ENV_MARKERS`) has a non-empty value in ``env`` (default:
    ``os.environ``) OR its config directory (:data:`_DISK_MARKERS`) exists
    under ``root``. The result is the union of both marker kinds,
    de-duplicated, in :data:`HARNESSES` order.
    """
    environment = dict(env) if env is not None else dict(os.environ)
    return [
        harness
        for harness in HARNESSES
        if environment.get(_ENV_MARKERS[harness], "").strip()
        or (root / _DISK_MARKERS[harness]).is_dir()
    ]


def _frontmatter_markdown(harness: str, role: str, extra_lines: list[str]) -> str:
    """Markdown file with ``---`` frontmatter (name/description + extras)."""
    tools = role_tools(role)
    lines = [
        "---",
        f"name: {role}",
        f"description: {_ROLE_DESCRIPTIONS[role]}",
        *extra_lines,
        f"tools: {', '.join(tools)}",
        "---",
        "",
        _ROLE_BODIES[role],
    ]
    return "\n".join(lines)


def _render_claude_code(role: str) -> str:
    """claude-code: markdown frontmatter with the tools comma list."""
    return _frontmatter_markdown("claude-code", role, [])


def _render_cursor(role: str) -> str:
    """cursor: markdown frontmatter with readonly + tools."""
    readonly = "true" if role in _READ_ONLY_ROLES else "false"
    return _frontmatter_markdown("cursor", role, [f"readonly: {readonly}"])


def _render_antigravity(role: str) -> str:
    """antigravity: markdown frontmatter with an explicit YAML tools list."""
    tools = role_tools(role)
    tool_lines = [f"  - {tool}" for tool in tools]
    lines = [
        "---",
        f"name: {role}",
        f"description: {_ROLE_DESCRIPTIONS[role]}",
        "tools:",
        *tool_lines,
        "---",
        "",
        _ROLE_BODIES[role],
    ]
    return "\n".join(lines)


def _render_opencode(role: str) -> str:
    """opencode: markdown frontmatter with mode + tools + permission rules."""
    tools = role_tools(role)

    def permission(capability: str) -> str:
        return "allow" if capability in tools else "deny"

    lines = [
        "---",
        f"name: {role}",
        f"description: {_ROLE_DESCRIPTIONS[role]}",
        "mode: subagent",
        f"tools: {', '.join(tools)}",
        "permission:",
        f"  edit: {permission('Edit')}",
        f"  write: {permission('Write')}",
        f"  bash: {permission('Bash')}",
        "---",
        "",
        _ROLE_BODIES[role],
    ]
    return "\n".join(lines)


def _render_codex(role: str) -> str:
    """codex: TOML with name/description/tools + sandbox mode."""
    tools = role_tools(role)
    sandbox = "workspace-write" if "Write" in tools else "read-only"
    lines = [
        "# Visceral subagent file (codex native schema),",
        "# materialized by visceral init-agents.",
        f"name = {json.dumps(role)}",
        f"description = {json.dumps(_ROLE_DESCRIPTIONS[role])}",
        f"tools = {json.dumps(list(tools))}",
        f"sandbox = {json.dumps(sandbox)}",
        "",
    ]
    return "\n".join(lines)


def _render_mistral_vibe(role: str) -> str:
    """mistral-vibe: TOML with agent_type = "subagent" + tools + read_only."""
    tools = role_tools(role)
    read_only = "true" if role in _READ_ONLY_ROLES else "false"
    lines = [
        "# Visceral subagent file (mistral-vibe native schema),",
        "# materialized by visceral init-agents.",
        'agent_type = "subagent"',
        f"name = {json.dumps(role)}",
        f"description = {json.dumps(_ROLE_DESCRIPTIONS[role])}",
        f"tools = {json.dumps(list(tools))}",
        f"read_only = {read_only}",
        "",
    ]
    return "\n".join(lines)


_RENDERERS = {
    "claude-code": _render_claude_code,
    "codex": _render_codex,
    "cursor": _render_cursor,
    "mistral-vibe": _render_mistral_vibe,
    "antigravity": _render_antigravity,
    "opencode": _render_opencode,
}


def _render(harness: str, role: str) -> tuple[str, str]:
    """Render one agent file; return (repo-relative POSIX path, content)."""
    relpath = _REL_PATHS[harness].format(role=role)
    return relpath, _RENDERERS[harness](role)


def init_agents(
    root: Path,
    *,
    target: str = "auto",
    env: Mapping[str, str] | None = None,
) -> BootstrapResult:
    """Materialize the four role files for the target harness(es) under ``root``.

    ``target`` is one of :data:`HARNESSES` or ``"auto"`` (detect via
    :func:`detect_harnesses`; materialize for ALL detected; fail closed when
    none). Safety: refuses a root resolving to the user home, refuses any
    target path resolving outside the root (symlink escape), writes
    atomically, and skips byte-identical files (idempotent re-runs).
    Raises ``VISCERAL_BOOTSTRAP_INVALID`` on any refusal.
    """
    resolved_root = root.expanduser().resolve()
    if resolved_root == Path.home().resolve():
        raise VisceralError.bootstrap_invalid(
            f"refusing to materialize agent files directly in the user home "
            f"({resolved_root}); pass a repository root via --root"
        )
    if target == "auto":
        targets = detect_harnesses(resolved_root, env)
        if not targets:
            raise VisceralError.bootstrap_invalid(
                f"no harness detected under {resolved_root} (no env marker, no "
                f"config directory); pass --target explicitly"
            )
    elif target in HARNESSES:
        targets = [target]
    else:
        raise VisceralError.bootstrap_invalid(
            f"unknown target {target!r}; valid targets: auto, {', '.join(HARNESSES)}"
        )
    files: list[WrittenFile] = []
    for harness in targets:
        for role in ROLES:
            relpath, content = _render(harness, role)
            target_path = resolved_root / relpath
            resolved_target = target_path.resolve()
            try:
                resolved_target.relative_to(resolved_root)
            except ValueError:
                raise VisceralError.bootstrap_invalid(
                    f"refusing to write outside the given root: {relpath!r} "
                    f"resolves outside {resolved_root} via a symlink"
                ) from None
            target_path.parent.mkdir(parents=True, exist_ok=True)
            if target_path.is_file() and target_path.read_text(encoding="utf-8") == content:
                files.append(WrittenFile(path=relpath, status="unchanged"))
                continue
            write_file_atomic(target_path, content)
            files.append(WrittenFile(path=relpath, status="written"))
    return BootstrapResult(root=str(resolved_root), targets=targets, files=files)
