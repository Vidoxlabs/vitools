"""One tested release script for ViTools per-tool releases.

Usage:
  ``uv run python scripts/release.py [OPTIONS] [TAG]``

Options: ``--dry-run``, ``--verify-install``, ``--out-dir DIR``, ``--root DIR``.

Both ``.github/workflows/release.yml`` (real mode, on a ``*-v*`` tag push) and
the CI ``release-dry-run`` job (``--dry-run`` on every pull request) call THIS
script; it is the single home of the release pipeline (decision recorded in
docs/decisions.md, 2026-12-27 R2-M4). The pipeline:

1. **Verify the tag** against the tool manifests — ``<tool>-v<version>`` where
   name and version come from that tool's ``vitool.toml`` (reuses
   ``scripts/verify_release_tag.py`` logic). Refuses with a clear message and
   exit 1 on a malformed tag, an unknown tool, a bundle slug, or a version
   mismatch — before anything is built.
2. **Build the wheel**: ``uv build --wheel --package <package> --out-dir <dir>``.
3. **Export the CycloneDX 1.5 SBOM**:
   ``uv export --package <package> --format cyclonedx1.5 --frozen``
   ``--output-file <dir>/<tool>.sbom.cdx.json``.
4. **Write SHA-256 digests** of the wheel and SBOM to ``<dir>/SHA256SUMS``
   (sha256sum-compatible ``<hex>  <name>`` lines, computed in Python so the
   step works on Windows runners too).
5. With ``--verify-install``: **prove the built wheel installs** in a clean
   temp venv outside the workspace (base dependencies only — the ``[asr]``
   extra is never installed): ``<tool> --version`` exits 0 and a real
   ``<tool>-mcp`` stdio handshake (initialize -> tools/list) passes, reusing
   ``vitools_core.smoke``.
6. **Real mode only** (never with ``--dry-run``): create a **DRAFT** GitHub
   release attaching the wheel, SBOM, and digests
   (``gh release create --draft --verify-tag``). A dry-run never creates a
   release or a tag; only the release workflow may create releases, and only
   drafts — publishing is an owner-only manual action.

The tag comes from the positional argument, else from the tag-event
environment (``GITHUB_REF_TYPE=tag`` + ``GITHUB_REF_NAME``) — a single target
writing flat into ``--out-dir``. In ``--dry-run`` only, with no tag given, the
pipeline runs ONCE PER TOOL MANIFEST (every tool, sorted by slug — not just the
first): each tool's synthetic tag (a string argument only; no git tag is
created) is verified and built into its own ``<out-dir>/<tool>/`` subdirectory
so per-tool artifacts never collide.

Every subprocess call uses an argument list (never ``shell=True``), always has
a timeout, and detaches stdin (``DEVNULL``). Exit codes: 0 success, 1 any
failure with a clear stderr message, 2 bad usage. ``--root`` exists for
tests (same convention as ``vitools validate --root``); it defaults to the
repository root resolved from this script's location.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from verify_release_tag import verify_tag
from vitools_core.manifest import Unit, load_units, resolve_root
from vitools_core.smoke import smoke_mcp_command

BUILD_TIMEOUT_SECONDS = 600.0
EXPORT_TIMEOUT_SECONDS = 300.0
VENV_TIMEOUT_SECONDS = 300.0
INSTALL_TIMEOUT_SECONDS = 600.0
VERSION_TIMEOUT_SECONDS = 60.0
HANDSHAKE_TIMEOUT_SECONDS = 120.0
RELEASE_TIMEOUT_SECONDS = 120.0

DIGESTS_FILENAME = "SHA256SUMS"


class UsageError(Exception):
    """Bad invocation; exits 2 with the message."""


class ReleaseError(Exception):
    """A release step failed; exits 1 with the message."""


@dataclass(frozen=True)
class Options:
    """One release run's resolved options."""

    tag: str | None
    dry_run: bool
    verify_install: bool
    out_dir: Path


@dataclass(frozen=True)
class ReleaseArtifacts:
    """The files one release run produced."""

    out_dir: Path
    wheel: Path
    sbom: Path
    digests: Path


@dataclass(frozen=True)
class ReleaseTarget:
    """One (tag, out_dir) pair the release pipeline will process."""

    tag: str
    out_dir: Path


def _run(
    command: Sequence[str], *, cwd: Path, timeout: float
) -> subprocess.CompletedProcess[bytes]:
    """Run one subprocess: argument list, timeout, stdin detached, output captured."""
    argv = list(command)
    try:
        completed = subprocess.run(
            argv,
            cwd=cwd,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
        )
    except subprocess.TimeoutExpired:
        raise ReleaseError(f"command timed out after {timeout}s: {' '.join(argv)}") from None
    except OSError as exc:
        raise ReleaseError(f"cannot run {argv[0]!r}: {exc}") from None
    if completed.returncode != 0:
        tail = completed.stderr.decode("utf-8", errors="replace").strip()[-500:]
        raise ReleaseError(
            f"command failed (exit {completed.returncode}): {' '.join(argv)}\n{tail}"
        )
    return completed


def resolve_targets(
    argv_tag: str | None,
    *,
    dry_run: bool,
    root: Path,
    env: Mapping[str, str],
    out_dir: Path,
) -> list[ReleaseTarget]:
    """Resolve the (tag, out_dir) targets for this run.

    Resolution order:
    1. An explicit argv tag, or the tag-event environment (GITHUB_REF_TYPE=tag
       with GITHUB_REF_NAME): a SINGLE target writing flat into ``out_dir``.
    2. No tag + ``--dry-run``: ONE target PER tool manifest (every tool, sorted
       by slug — not just the first), each writing into ``out_dir/<slug>/`` so
       per-tool artifacts never collide. The synthetic tag is a string used as
       an argument only; no git tag is created.
    3. No tag + real mode: UsageError (a real release always names its tag).
    """
    if argv_tag:
        return [ReleaseTarget(argv_tag, out_dir)]
    if env.get("GITHUB_REF_TYPE") == "tag" and env.get("GITHUB_REF_NAME"):
        return [ReleaseTarget(str(env["GITHUB_REF_NAME"]), out_dir)]
    if dry_run:
        units, errors = load_units(root)
        if errors:
            raise ReleaseError("manifest errors: " + "; ".join(str(error) for error in errors))
        tools = sorted((unit for unit in units if unit.kind == "tool"), key=lambda u: u.slug)
        if not tools:
            raise ReleaseError("no tool manifests found; cannot derive synthetic tags")
        targets: list[ReleaseTarget] = []
        for unit in tools:
            tag = f"{unit.slug}-v{unit.version}"
            print(
                f"no tag given; derived synthetic tag {tag!r} from {unit.manifest_path}",
                file=sys.stderr,
            )
            targets.append(ReleaseTarget(tag, out_dir / unit.slug))
        return targets
    raise UsageError(
        "no tag given: pass TAG as an argument, or run on a tag push "
        "(GITHUB_REF_TYPE=tag with GITHUB_REF_NAME set)"
    )


def package_name_for(unit: Unit) -> str:
    """The distributable package name for a tool unit."""
    if unit.runtime is not None:
        return unit.runtime.package_name
    return f"vitools-{unit.slug}"


def build_wheel(root: Path, package: str, out_dir: Path) -> Path:
    """Build the tool's wheel into ``out_dir``; return the wheel path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    _run(
        ["uv", "build", "--wheel", "--package", package, "--out-dir", str(out_dir)],
        cwd=root,
        timeout=BUILD_TIMEOUT_SECONDS,
    )
    wheels = sorted(out_dir.glob("*.whl"))
    if len(wheels) != 1:
        names = [wheel.name for wheel in wheels]
        raise ReleaseError(
            f"expected exactly one wheel in {out_dir}, found {len(wheels)}: {names} "
            "(use a clean output directory)"
        )
    return wheels[0]


def export_sbom(root: Path, package: str, tool: str, out_dir: Path) -> Path:
    """Export the CycloneDX 1.5 SBOM for the package; return the SBOM path."""
    sbom = out_dir / f"{tool}.sbom.cdx.json"
    _run(
        [
            "uv",
            "export",
            "--package",
            package,
            "--format",
            "cyclonedx1.5",
            "--frozen",
            "--output-file",
            str(sbom),
        ],
        cwd=root,
        timeout=EXPORT_TIMEOUT_SECONDS,
    )
    if not sbom.is_file():
        raise ReleaseError(f"uv export did not produce {sbom}")
    return sbom


def sha256_file(path: Path) -> str:
    """The SHA-256 hex digest of one file's bytes."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_digests(artifacts: Sequence[Path], out_dir: Path) -> Path:
    """Write ``SHA256SUMS`` (sha256sum format, LF endings, sorted by file name)."""
    lines = [
        f"{sha256_file(path)}  {path.name}" for path in sorted(artifacts, key=lambda p: p.name)
    ]
    digests = out_dir / DIGESTS_FILENAME
    digests.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return digests


def _venv_binary(venv: Path, binary: str) -> Path:
    """The installed entry-point binary inside a venv, cross-platform."""
    scripts = venv / ("Scripts" if sys.platform == "win32" else "bin")
    name = binary + (".exe" if sys.platform == "win32" else "")
    return scripts / name


def verify_wheel_install(root: Path, unit: Unit, wheel: Path) -> None:
    """Install the built wheel in a clean temp venv and prove CLI + MCP handshake.

    The venv lives outside the workspace and installs the wheel with its BASE
    dependencies only (``uv pip install <wheel>`` never pulls the ``[asr]``
    extra). Proves: ``<cli> --version`` exits 0, and the MCP stdio server
    completes a real initialize -> tools/list handshake with exact tool parity
    (via ``vitools_core.smoke``).
    """
    entrypoints = unit.entrypoints
    cli_binary = entrypoints.cli.binary if entrypoints is not None and entrypoints.cli else None
    mcp = entrypoints.mcp if entrypoints is not None else None
    with tempfile.TemporaryDirectory(prefix="vitools-release-venv-") as tmp:
        venv = Path(tmp) / "venv"
        _run(["uv", "venv", str(venv), "--python", "3.12"], cwd=root, timeout=VENV_TIMEOUT_SECONDS)
        venv_python = _venv_binary(venv, "python")
        # Base dependencies only: installing the wheel file never selects extras.
        _run(
            ["uv", "pip", "install", "--python", str(venv_python), str(wheel)],
            cwd=root,
            timeout=INSTALL_TIMEOUT_SECONDS,
        )
        if cli_binary is not None:
            completed = _run(
                [str(_venv_binary(venv, cli_binary)), "--version"],
                cwd=root,
                timeout=VERSION_TIMEOUT_SECONDS,
            )
            version_line = completed.stdout.decode("utf-8", errors="replace").strip()
            print(f"clean-venv wheel proof: {cli_binary} --version -> {version_line!r} (exit 0)")
        else:
            print("clean-venv wheel proof: no CLI entrypoint declared; skipped --version")
        if mcp is not None:
            result = smoke_mcp_command(
                [str(_venv_binary(venv, mcp.binary))],
                declared_tools=mcp.tools,
                timeout=HANDSHAKE_TIMEOUT_SECONDS,
                target="wheel-mcp",
            )
            if not result.ok:
                raise ReleaseError(f"clean-venv MCP handshake failed: {result.detail}")
            print(
                f"clean-venv wheel proof: {mcp.binary} handshake ok "
                f"(initialize -> tools/list: {', '.join(mcp.tools)})"
            )
        else:
            print("clean-venv wheel proof: no MCP entrypoint declared; skipped handshake")


def create_draft_release(
    root: Path, tag: str, unit: Unit, artifacts: ReleaseArtifacts, env: Mapping[str, str]
) -> None:
    """Create a DRAFT GitHub release attaching the artifacts. Never publishes.

    Requires ``GH_TOKEN`` or ``GITHUB_TOKEN`` in the environment (the release
    workflow supplies the automatic workflow token). The ``--draft`` flag is
    what keeps this from ever creating a published release.
    """
    if not env.get("GH_TOKEN") and not env.get("GITHUB_TOKEN"):
        raise ReleaseError(
            "real mode needs GH_TOKEN or GITHUB_TOKEN in the environment "
            "to create the draft release (the release workflow supplies it)"
        )
    command = [
        "gh",
        "release",
        "create",
        tag,
        "--draft",
        "--verify-tag",
        "--title",
        f"{unit.slug} v{unit.version}",
        "--notes",
        f"Automated DRAFT release for {unit.slug} {unit.version}; artifacts built "
        "by scripts/release.py. Review and publish manually (owner-only step).",
        str(artifacts.wheel),
        str(artifacts.sbom),
        str(artifacts.digests),
    ]
    _run(command, cwd=root, timeout=RELEASE_TIMEOUT_SECONDS)
    print(f"created DRAFT release for tag {tag!r} (not published)")


def _append_github_output(env: Mapping[str, str], unit: Unit, package: str) -> None:
    """Append tool=/package=/version= lines to $GITHUB_OUTPUT when it is set."""
    output_file = env.get("GITHUB_OUTPUT")
    if not output_file:
        return
    with Path(output_file).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(f"tool={unit.slug}\npackage={package}\nversion={unit.version}\n")


def run_release(root: Path, options: Options, env: Mapping[str, str]) -> list[ReleaseArtifacts]:
    """Run the full pipeline for every resolved target; raise on any failure."""
    targets = resolve_targets(
        options.tag, dry_run=options.dry_run, root=root, env=env, out_dir=options.out_dir
    )
    return [_run_target(root, target, options, env) for target in targets]


def _run_target(
    root: Path, target: ReleaseTarget, options: Options, env: Mapping[str, str]
) -> ReleaseArtifacts:
    """Run the pipeline for ONE (tag, out_dir) target."""
    tag = target.tag
    verification = verify_tag(root, tag)
    if not verification.ok or verification.unit is None:
        raise ReleaseError(str(verification.error))
    unit = verification.unit
    package = package_name_for(unit)
    print(f"tag {tag!r} verified: tool={unit.slug} package={package} version={unit.version}")
    _append_github_output(env, unit, package)

    out_dir = target.out_dir
    wheel = build_wheel(root, package, out_dir)
    sbom = export_sbom(root, package, unit.slug, out_dir)
    digests = write_digests([wheel, sbom], out_dir)
    artifacts = ReleaseArtifacts(out_dir=out_dir, wheel=wheel, sbom=sbom, digests=digests)
    print(f"wheel: {wheel.name} ({wheel.stat().st_size} bytes)")
    print(f"sbom: {sbom.name} ({sbom.stat().st_size} bytes)")
    print(f"digests ({digests.name}):")
    print(digests.read_text(encoding="utf-8"), end="")

    if options.verify_install:
        verify_wheel_install(root, unit, wheel)
    if options.dry_run:
        print("dry-run: all checks passed; no release and no tag created")
    else:
        create_draft_release(root, tag, unit, artifacts, env)
    return artifacts


def main(argv: Sequence[str]) -> int:
    """CLI entry point: parse args, run the pipeline, map errors to exit codes."""
    parser = argparse.ArgumentParser(
        prog="release.py",
        description="Verify a per-tool tag, build the wheel + SBOM + digests, "
        "and (real mode only) create a DRAFT GitHub release.",
    )
    parser.add_argument("tag", nargs="?", help="release tag <tool>-v<version>")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="perform all checks and write artifacts without creating any release",
    )
    parser.add_argument(
        "--verify-install",
        action="store_true",
        help="also prove the built wheel installs in a clean temp venv (--version + MCP handshake)",
    )
    parser.add_argument(
        "--out-dir",
        default="dist",
        help="artifact output directory (default: <root>/dist)",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="repository root (default: resolved from this script's location; for tests)",
    )
    args = parser.parse_args(argv[1:])

    root = resolve_root(Path(args.root) if args.root else Path(__file__).resolve().parent.parent)
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = root / out_dir
    options = Options(
        tag=args.tag,
        dry_run=args.dry_run,
        verify_install=args.verify_install,
        out_dir=out_dir,
    )
    try:
        run_release(root, options, os.environ)
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ReleaseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
