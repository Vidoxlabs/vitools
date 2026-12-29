"""The ``yt-md-mcp`` stdio MCP server (RFC Section 4.3).

Tools: ``yt_transcribe``, ``yt_metadata``, ``yt_doctor`` on
``MCPServer("yt-md", version=...)`` (correction 12: the version is passed
explicitly). Domain failures raise ``ToolError`` with the error code
CONTAINED in the text. All logging goes to stderr; nothing but JSON-RPC
frames is ever written to stdout.
"""

from __future__ import annotations

import logging
import sys
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from yt_md import __version__
from yt_md.doctor import EnvironmentReport, run_doctor
from yt_md.errors import YtMdError
from yt_md.models import DEFAULT_LANGUAGES, DEFAULT_OUTPUT_DIR
from yt_md.pipeline import (
    MetadataResult,
    TranscribeOptions,
    Transcriber,
    TranscribeResult,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
log = logging.getLogger("yt-md")

server = MCPServer(name="yt-md", version=__version__)


def _tool_error(exc: YtMdError) -> ToolError:
    """ToolError text CONTAINS the code (the SDK prefixes its own text)."""
    return ToolError(f"[{exc.code}] {exc.message} Remediation: {exc.remediation}")


@server.tool(
    name="yt_transcribe",
    description=(
        "Transcribe a YouTube video into a Markdown note on disk (captions "
        "first, local Whisper ASR fallback). Returns compact index data with "
        "1-based chapter heading lines; the full untrusted transcript stays "
        "on disk."
    ),
    annotations=ToolAnnotations(
        title="YouTube to Markdown Transcribe",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def yt_transcribe(
    url_or_id: Annotated[
        str, Field(min_length=11, max_length=2048, description="YouTube video URL or 11-char ID.")
    ],
    output_dir: Annotated[
        str, Field(description="Workspace-relative or permitted directory for the .md file.")
    ] = DEFAULT_OUTPUT_DIR,
    languages: Annotated[
        list[str], Field(description="Preferred BCP-47 language codes in priority order.")
    ] = list(DEFAULT_LANGUAGES),  # noqa: B006 - documented default, never mutated
    max_tier: Annotated[
        Literal["captions", "asr"],
        Field(description="Stop after captions or allow local Whisper ASR fallback."),
    ] = "asr",
    allow_translation: Annotated[
        bool,
        Field(description="Allow YouTube caption translation if the preferred language is absent."),
    ] = False,
    whisper_model: Annotated[
        str | None, Field(description="Optional override for the MLX or Faster-Whisper model ID.")
    ] = None,
    force_refresh: Annotated[
        bool, Field(description="Re-extract and overwrite the cached Markdown note.")
    ] = False,
    allow_low_quality: Annotated[
        bool,
        Field(
            description=(
                "Write the note even when the transcript quality gate fails; "
                "the quality status is recorded in the frontmatter and sidecar."
            )
        ),
    ] = False,
    emit_timeline: Annotated[
        bool,
        Field(description="Write the <note-stem>.timeline.json sidecar next to the note."),
    ] = True,
) -> TranscribeResult:
    """Transcribe one video; raise ToolError on any domain failure."""
    try:
        options = TranscribeOptions(
            url_or_id=url_or_id,
            output_dir=output_dir,
            languages=list(languages),
            max_tier=max_tier,
            allow_translation=allow_translation,
            whisper_model=whisper_model,
            force_refresh=force_refresh,
            allow_low_quality=allow_low_quality,
            emit_timeline=emit_timeline,
        )
        return Transcriber().transcribe(options)
    except YtMdError as exc:
        log.info("yt_transcribe failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="yt_metadata",
    description=(
        "Non-downloading video metadata (title, channel, duration, chapters) "
        "plus available manual and generated caption languages."
    ),
    annotations=ToolAnnotations(
        title="YouTube to Markdown Metadata",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def yt_metadata(
    url_or_id: Annotated[
        str, Field(min_length=11, max_length=2048, description="YouTube video URL or 11-char ID.")
    ],
) -> MetadataResult:
    """Inspect one video; raise ToolError on any domain failure."""
    try:
        return Transcriber().metadata(url_or_id)
    except YtMdError as exc:
        log.info("yt_metadata failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="yt_doctor",
    description=(
        "Report local platform architecture, MLX/Faster-Whisper availability, "
        "ffmpeg presence, and JS runtimes for yt-dlp-ejs. Exits 0 with a "
        "structured report even when optional dependencies are missing."
    ),
    annotations=ToolAnnotations(
        title="YouTube to Markdown Doctor",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def yt_doctor() -> EnvironmentReport:
    """Report environment readiness; missing optional deps are reported, not fatal.

    Deliberately calls ``run_doctor()`` with no arguments: the default report
    is strictly offline (open_world_hint=False), and the active proxy
    connectivity probe is a CLI-only flag (``yt-md doctor --probe-proxy``)
    that is NOT exposed over MCP.
    """
    return run_doctor()


def main() -> None:
    """Run the stdio server; never print anything to stdout."""
    server.run()


if __name__ == "__main__":
    main()
