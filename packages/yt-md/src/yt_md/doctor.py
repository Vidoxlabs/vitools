"""Environment doctor (RFC Section 4.4; M5 gate expectations).

``run_doctor()`` PRODUCES a report; it does not fail when optional
dependencies are missing. The CLI exits 0 whenever the report was produced
successfully (even with ffmpeg/deno absent) and non-zero only on an internal
error. This choice is recorded in docs/decisions.md.

Heavy libraries are never imported here: availability is probed with
``importlib.util.find_spec`` and ``shutil.which`` (correction 16).
"""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import sys

from pydantic import BaseModel, Field

from yt_md import __version__
from yt_md.asr import asr_backend_for_platform, default_model_for_backend

JS_RUNTIME_NAMES: tuple[str, ...] = ("deno", "node", "qjs", "bun")


class BinaryStatus(BaseModel):
    """Presence of one external binary on PATH."""

    name: str
    present: bool
    path: str | None = None


class AsrStatus(BaseModel):
    """Local ASR backend availability for this platform."""

    backend: str = Field(description="'mlx-whisper', 'faster-whisper', or 'unsupported'")
    supported: bool
    available: bool = Field(description="Whether the backend library is importable")
    default_model: str | None = None
    reason: str = ""


class CaptionStatus(BaseModel):
    """Tier 1 caption readiness."""

    available: bool = Field(description="Whether youtube-transcript-api is importable")
    proxy_configured: bool
    notes: list[str] = Field(default_factory=list)


class EnvironmentReport(BaseModel):
    """The structured yt_doctor / yt-md doctor payload."""

    tool: str = "yt-md"
    version: str
    platform: str
    machine: str
    python_version: str
    ffmpeg: BinaryStatus
    js_runtimes: list[BinaryStatus]
    asr: AsrStatus
    captions: CaptionStatus
    warnings: list[str] = Field(default_factory=list)


def _find_spec_name(module: str) -> bool:
    """Whether a top-level module is importable, without importing it."""
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def run_doctor(env: dict[str, str] | None = None) -> EnvironmentReport:
    """Produce the environment report; never raises for missing optional deps."""
    environment: dict[str, str] = dict(env) if env is not None else dict(os.environ)
    warnings: list[str] = []

    ffmpeg_path = shutil.which("ffmpeg")
    ffmpeg = BinaryStatus(name="ffmpeg", present=ffmpeg_path is not None, path=ffmpeg_path)
    if not ffmpeg.present:
        warnings.append(
            "ffmpeg not found on PATH; Tier 2 audio extraction and the ASR "
            "fallback will fail (captions still work)"
        )

    js_runtimes = [
        BinaryStatus(name=name, present=shutil.which(name) is not None, path=shutil.which(name))
        for name in JS_RUNTIME_NAMES
    ]
    if not any(runtime.present for runtime in js_runtimes):
        warnings.append(
            "no JavaScript runtime (deno, node, qjs, bun) found on PATH; yt-dlp-ejs "
            "challenge solving may fail"
        )

    machine = platform.machine()
    backend = asr_backend_for_platform(sys.platform, machine)
    default_model = default_model_for_backend(backend)
    if backend == "unsupported":
        asr = AsrStatus(
            backend=backend,
            supported=False,
            available=False,
            default_model=None,
            reason=(
                "local ASR is unsupported on Intel macOS: onnxruntime ships no "
                "Intel macOS wheel, so faster-whisper is excluded from all macOS; "
                "captions remain available"
            ),
        )
        warnings.append(asr.reason)
    else:
        module = "mlx_whisper" if backend == "mlx-whisper" else "faster_whisper"
        available = _find_spec_name(module)
        asr = AsrStatus(
            backend=backend,
            supported=True,
            available=available,
            default_model=default_model,
            reason="" if available else f"the {module} package is not importable",
        )
        if not available:
            warnings.append(f"the {backend} package is not importable; the ASR fallback will fail")

    captions_available = _find_spec_name("youtube_transcript_api")
    proxy_configured = bool(
        environment.get("YT_MD_WEBSHARE_USER") and environment.get("YT_MD_WEBSHARE_PASS")
    ) or bool(environment.get("YT_MD_PROXY_URL"))
    caption_notes: list[str] = []
    if not captions_available:
        caption_notes.append("youtube-transcript-api is not importable")
        warnings.append("youtube-transcript-api is not importable; captions will fail")
    if not proxy_configured:
        caption_notes.append(
            "no proxy configured (YT_MD_WEBSHARE_USER/PASS or YT_MD_PROXY_URL); "
            "blocked IPs will fail with YT_IP_BLOCKED"
        )

    return EnvironmentReport(
        version=__version__,
        platform=sys.platform,
        machine=machine,
        python_version=platform.python_version(),
        ffmpeg=ffmpeg,
        js_runtimes=js_runtimes,
        asr=asr,
        captions=CaptionStatus(
            available=captions_available,
            proxy_configured=proxy_configured,
            notes=caption_notes,
        ),
        warnings=warnings,
    )


def report_summary(report: EnvironmentReport) -> str:
    """A short human-readable summary (CLI non-JSON output)."""
    lines = [
        f"yt-md {report.version} doctor",
        f"platform: {report.platform} ({report.machine}), python {report.python_version}",
        f"ffmpeg: {'present' if report.ffmpeg.present else 'MISSING'}",
        "js runtimes: "
        + ", ".join(
            f"{runtime.name}={'yes' if runtime.present else 'no'}" for runtime in report.js_runtimes
        ),
        f"asr: {report.asr.backend} "
        f"(supported={report.asr.supported}, available={report.asr.available})",
        f"captions: available={report.captions.available}, "
        f"proxy_configured={report.captions.proxy_configured}",
    ]
    for warning in report.warnings:
        lines.append(f"warning: {warning}")
    return "\n".join(lines)
