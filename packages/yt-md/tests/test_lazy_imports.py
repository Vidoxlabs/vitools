"""Lazy-import tests (correction 16).

Proves that importing every yt_md module, running ``--version`` and
``doctor`` never imports the heavy/optional dependencies (yt-dlp,
youtube-transcript-api, mlx-whisper, faster-whisper, and — round-3 M5 — the
[sheets] extra's google-auth/requests). The import blocker uses
``find_spec`` (the legacy ``find_module`` hook was removed in Python 3.12 and
would be silently ignored); a negative control proves the blocker actually
blocks. The companion wheel install check (uv build + temp venv +
``yt-md --version``) is run manually as a gate step because ``uv build``
needs build-backend resolution; see docs/decisions.md.
"""

from __future__ import annotations

import subprocess
import sys

HEAVY_MODULES = (
    "yt_dlp",
    "youtube_transcript_api",
    "mlx_whisper",
    "faster_whisper",
    "google",
    "requests",
)

BLOCKER_PREAMBLE = """
import sys

HEAVY = ("yt_dlp", "youtube_transcript_api", "mlx_whisper", "faster_whisper", "google", "requests")

class Blocker:
    \"\"\"Meta-path finder that raises ImportError for heavy modules (3.12 find_spec).\"\"\"

    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in HEAVY:
            raise ImportError(f"blocked heavy import: {name}")
        return None

sys.meta_path.insert(0, Blocker())
"""

NEGATIVE_CONTROL_SCRIPT = (
    BLOCKER_PREAMBLE
    + """
try:
    import yt_dlp  # noqa: F401
except ImportError:
    print("blocker-active")
else:
    raise SystemExit("BLOCKER INERT: yt_dlp imported despite the blocker")
"""
)

LAZY_IMPORTS_SCRIPT = (
    BLOCKER_PREAMBLE
    + """
import yt_md.asr
import yt_md.batch
import yt_md.captions
import yt_md.cli
import yt_md.doctor
import yt_md.errors
import yt_md.formatter
import yt_md.index
import yt_md.mcp_server
import yt_md.media
import yt_md.models
import yt_md.pipeline
import yt_md.proxy
import yt_md.sheets
import yt_md.urls

report = yt_md.doctor.run_doctor(env={})
assert report.tool == "yt-md"

for module in HEAVY:
    assert module not in sys.modules, f"{module} was imported eagerly"

print("lazy-imports-ok")
"""
)

VERSION_SCRIPT = (
    BLOCKER_PREAMBLE
    + """
from yt_md.cli import main

try:
    main(["--version"])
except SystemExit as exc:
    assert exc.code == 0, exc.code
else:
    raise AssertionError("--version should exit")

for module in HEAVY:
    assert module not in sys.modules, f"{module} was imported eagerly"
print("version-lazy-ok")
"""
)


def run_script(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        timeout=120,
        check=False,
        text=True,
        stdin=subprocess.DEVNULL,
    )


def test_import_blocker_negative_control() -> None:
    """The blocker must actually block; otherwise the other tests are vacuous."""
    proc = run_script(NEGATIVE_CONTROL_SCRIPT)
    assert proc.returncode == 0, proc.stderr
    assert "blocker-active" in proc.stdout


def test_heavy_dependencies_never_imported_eagerly() -> None:
    proc = run_script(LAZY_IMPORTS_SCRIPT)
    assert proc.returncode == 0, proc.stderr
    assert "lazy-imports-ok" in proc.stdout


def test_version_flag_works_without_heavy_dependencies() -> None:
    proc = run_script(VERSION_SCRIPT)
    assert proc.returncode == 0, proc.stderr
    assert "0.1.0" in proc.stdout
    assert "version-lazy-ok" in proc.stdout
