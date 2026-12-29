"""Environment doctor (RFC Section 4.4; M5 gate expectations).

``run_doctor()`` PRODUCES a report; it does not fail when optional
dependencies are missing. The CLI exits 0 whenever the report was produced
successfully (even with ffmpeg/deno absent) and non-zero only on an internal
error. This choice is recorded in docs/decisions.md.

Heavy libraries are never imported here: availability is probed with
``importlib.util.find_spec`` and ``shutil.which`` (correction 16).

Proxy reporting (round-3 M1): the default run is strictly OFFLINE — it
validates the proxy configuration syntax, reports the mode
(``webshare_sticky`` / ``generic`` / ``none``), and shows a REDACTED endpoint
(credentials masked). The only network I/O in this module lives in
``_open_probe_request``, reached exclusively via the explicit CLI-only
``--probe-proxy`` flag (never exposed over MCP; ``yt_doctor`` keeps
``open_world_hint=False``).
"""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from yt_md import __version__
from yt_md.asr import (
    SpeechStatus,
    asr_backend_for_platform,
    default_model_for_backend,
    probe_speech_status,
)
from yt_md.errors import ASR_EXTRA_INSTALL_COMMAND
from yt_md.proxy import ProxySessionResolver, redact_proxy_url, strip_rotate_suffix

JS_RUNTIME_NAMES: tuple[str, ...] = ("deno", "node", "qjs", "bun")

#: Neutral, non-YouTube endpoint for the explicit --probe-proxy connectivity
#: test. Doctor must NEVER contact YouTube (zero live probes from this module).
PROBE_URL = "https://example.com/"

#: Short timeout for the explicit proxy probe (seconds).
PROBE_TIMEOUT_SECONDS = 10

#: Proxy URL schemes yt-dlp / requests understand; anything else is flagged.
KNOWN_PROXY_SCHEMES: frozenset[str] = frozenset({"http", "https", "socks4", "socks5", "socks5h"})

#: Characters that would corrupt a proxy URL's userinfo if present in a
#: Webshare username (the username is interpolated into the proxy URL).
_USERINFO_DELIMITERS = frozenset("@:/?# \t\r\n")

#: Platform note reported as the fix_command on Intel macOS (round-2 M2).
UNSUPPORTED_PLATFORM_NOTE = (
    "local ASR is unsupported on Intel macOS (onnxruntime ships no Intel macOS "
    "wheel, so faster-whisper is excluded from all macOS); captions remain "
    "available and no install command applies"
)


class BinaryStatus(BaseModel):
    """Presence of one external binary on PATH."""

    name: str
    present: bool
    path: str | None = None


class AsrStatus(BaseModel):
    """Local ASR backend availability for this platform (round-2 M2 tri-state)."""

    backend: str = Field(description="'mlx-whisper', 'faster-whisper', or 'unsupported'")
    supported: bool
    status: SpeechStatus = Field(
        description=(
            "Speech extra state: 'installed', 'not_installed' (the [asr] extra is "
            "missing), or 'unsupported_platform' (Intel macOS)"
        )
    )
    fix_command: str = Field(
        description=(
            "How to fix it: the uvx [asr] install command when not_installed, a "
            "platform note when unsupported_platform, empty when installed"
        )
    )
    default_model: str | None = None
    reason: str = ""


class CaptionStatus(BaseModel):
    """Tier 1 caption readiness."""

    available: bool = Field(description="Whether youtube-transcript-api is importable")
    proxy_configured: bool
    notes: list[str] = Field(default_factory=list)


class ProxyProbeResult(BaseModel):
    """Result of the explicit ``--probe-proxy`` connectivity test (CLI only)."""

    attempted: bool
    reachable: bool | None = Field(
        default=None,
        description="True only when a successful HTTP response came back through the proxy",
    )
    detail: str = ""


class ProxyStatus(BaseModel):
    """Offline proxy configuration report (round-3 M1); zero network I/O by default."""

    mode: str = Field(description="'webshare_sticky', 'generic', or 'none'")
    configured: bool
    valid: bool = Field(description="Whether the proxy configuration syntax is valid")
    endpoint: str | None = Field(
        default=None, description="REDACTED proxy endpoint; credentials are masked"
    )
    notes: list[str] = Field(default_factory=list)
    probe: ProxyProbeResult | None = Field(
        default=None, description="Set only by the explicit CLI --probe-proxy flag"
    )


class EnvironmentReport(BaseModel):
    """The structured yt_doctor / yt-md doctor payload."""

    tool: str = "yt-md"
    version: str
    platform: str
    machine: str
    python_version: str
    ffmpeg: BinaryStatus
    tesseract_available: bool = Field(
        description=(
            "Whether the tesseract OCR binary is on PATH (round-4 M1; needed "
            "only for --ocr keyframe text extraction)"
        )
    )
    js_runtimes: list[BinaryStatus]
    asr: AsrStatus
    captions: CaptionStatus
    proxy: ProxyStatus
    warnings: list[str] = Field(default_factory=list)


def _find_spec_name(module: str) -> bool:
    """Whether a top-level module is importable, without importing it."""
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def _validate_proxy_config(
    env: dict[str, str], resolver: ProxySessionResolver
) -> tuple[bool, list[str]]:
    """Offline syntax validation of the proxy configuration.

    Returns ``(valid, notes)``. Nothing here performs network I/O; a
    configuration is invalid when it clearly intends a proxy but is broken
    (incomplete credential pair, unparseable URL, URL-corrupting username).
    """
    notes: list[str] = []
    valid = True
    user = env.get("YT_MD_WEBSHARE_USER", "")
    password = env.get("YT_MD_WEBSHARE_PASS", "")
    if bool(user) != bool(password):
        valid = False
        missing = "YT_MD_WEBSHARE_PASS" if user else "YT_MD_WEBSHARE_USER"
        notes.append(
            f"only one of YT_MD_WEBSHARE_USER/YT_MD_WEBSHARE_PASS is set ({missing} is "
            "missing); the Webshare proxy is NOT active"
        )
    if resolver.mode == "webshare_sticky":
        base_user = strip_rotate_suffix(user)
        if not base_user:
            valid = False
            notes.append("the Webshare username is empty after stripping the -rotate suffix")
        elif any(char in _USERINFO_DELIMITERS for char in base_user):
            valid = False
            notes.append(
                "the Webshare username contains URL userinfo delimiters (@, :, /, or "
                "whitespace) that would corrupt the proxy URL"
            )
    elif resolver.mode == "generic":
        raw_url = env.get("YT_MD_PROXY_URL", "")
        try:
            parts = urlsplit(raw_url)
            host = parts.hostname
            scheme = parts.scheme
        except ValueError:
            host = None
            scheme = ""
        if not host:
            valid = False
            notes.append(
                f"YT_MD_PROXY_URL ({redact_proxy_url(raw_url)}) has no parseable "
                "scheme://host — expected e.g. http://<user>:<pass>@proxy.example.com:8080"
            )
        elif scheme not in KNOWN_PROXY_SCHEMES:
            valid = False
            notes.append(
                f"YT_MD_PROXY_URL scheme {scheme!r} is not one of {sorted(KNOWN_PROXY_SCHEMES)}"
            )
    return valid, notes


def _open_probe_request(url: str, proxy_url: str, timeout: float) -> int:
    """Open ONE proxied request and return the HTTP status code.

    This function is the ONLY network I/O in the doctor module. The default
    doctor path never calls it; only the explicit CLI ``--probe-proxy`` flag
    reaches it (via :func:`_probe_proxy`). Tests monkeypatch it directly, and
    the offline regression test booby-traps socket/urllib to prove the default
    path never gets here.
    """
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    )
    request = urllib.request.Request(url, headers={"User-Agent": "yt-md-doctor"})
    with opener.open(request, timeout=timeout) as response:
        return int(response.status)


def _probe_proxy(resolver: ProxySessionResolver) -> ProxyProbeResult:
    """Test proxy connectivity against a neutral non-YouTube endpoint.

    CLI-only (``yt-md doctor --probe-proxy``); never exposed over MCP. All
    reported detail is sanitized: exception class names and HTTP status codes
    only — raw error text can embed the credential-bearing proxy URL.
    """
    proxy_url = resolver.proxy_url()
    if proxy_url is None:
        return ProxyProbeResult(
            attempted=False, reachable=None, detail="no proxy configured; nothing to probe"
        )
    try:
        status = _open_probe_request(PROBE_URL, proxy_url, PROBE_TIMEOUT_SECONDS)
    except urllib.error.HTTPError as exc:
        # An HTTP response came back through the proxy (e.g. 407 proxy auth
        # required); the status code carries no credentials.
        return ProxyProbeResult(
            attempted=True, reachable=False, detail=f"HTTP {exc.code} from {PROBE_URL}"
        )
    except Exception as exc:
        return ProxyProbeResult(
            attempted=True, reachable=False, detail=f"probe failed ({type(exc).__name__})"
        )
    return ProxyProbeResult(
        attempted=True, reachable=status < 400, detail=f"HTTP {status} from {PROBE_URL}"
    )


def run_doctor(env: dict[str, str] | None = None, probe_proxy: bool = False) -> EnvironmentReport:
    """Produce the environment report; never raises for missing optional deps.

    ``probe_proxy`` defaults to False: the default run performs ZERO network
    I/O. Only the explicit CLI ``--probe-proxy`` flag passes True.
    """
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
    status = probe_speech_status(sys.platform, machine)
    if status == "unsupported_platform":
        asr = AsrStatus(
            backend=backend,
            supported=False,
            status=status,
            fix_command=UNSUPPORTED_PLATFORM_NOTE,
            default_model=None,
            reason=UNSUPPORTED_PLATFORM_NOTE,
        )
        warnings.append(UNSUPPORTED_PLATFORM_NOTE)
    else:
        module = "mlx_whisper" if backend == "mlx-whisper" else "faster_whisper"
        asr = AsrStatus(
            backend=backend,
            supported=True,
            status=status,
            fix_command="" if status == "installed" else ASR_EXTRA_INSTALL_COMMAND,
            default_model=default_model,
            reason="" if status == "installed" else f"the {module} package is not importable",
        )
        if status == "not_installed":
            warnings.append(
                f"the {backend} package is not importable; install the [asr] extra "
                "for the local ASR fallback (captions still work)"
            )

    captions_available = _find_spec_name("youtube_transcript_api")
    # Round-3 M1: offline proxy report — mode, syntax validation, REDACTED
    # endpoint. No network I/O unless probe_proxy was explicitly passed.
    resolver = ProxySessionResolver(environment)
    proxy_valid, proxy_notes = _validate_proxy_config(environment, resolver)
    proxy = ProxyStatus(
        mode=resolver.mode,
        configured=resolver.mode != "none",
        valid=proxy_valid,
        endpoint=resolver.redacted_endpoint(),
        notes=proxy_notes,
        probe=_probe_proxy(resolver) if probe_proxy else None,
    )
    proxy_configured = proxy.configured
    caption_notes: list[str] = []
    if not captions_available:
        caption_notes.append("youtube-transcript-api is not importable")
        warnings.append("youtube-transcript-api is not importable; captions will fail")
    if not proxy_configured:
        caption_notes.append(
            "no proxy configured (YT_MD_WEBSHARE_USER/PASS or YT_MD_PROXY_URL); "
            "blocked IPs will fail with YT_IP_BLOCKED"
        )
    if not proxy_valid:
        warnings.append(
            "the proxy configuration is invalid (see the proxy notes); proxied "
            "requests will likely fail"
        )

    return EnvironmentReport(
        version=__version__,
        platform=sys.platform,
        machine=machine,
        python_version=platform.python_version(),
        ffmpeg=ffmpeg,
        tesseract_available=shutil.which("tesseract") is not None,
        js_runtimes=js_runtimes,
        asr=asr,
        captions=CaptionStatus(
            available=captions_available,
            proxy_configured=proxy_configured,
            notes=caption_notes,
        ),
        proxy=proxy,
        warnings=warnings,
    )


def report_summary(report: EnvironmentReport) -> str:
    """A short human-readable summary (CLI non-JSON output)."""
    lines = [
        f"yt-md {report.version} doctor",
        f"platform: {report.platform} ({report.machine}), python {report.python_version}",
        f"ffmpeg: {'present' if report.ffmpeg.present else 'MISSING'}",
        f"tesseract: {'present' if report.tesseract_available else 'MISSING'}",
        "js runtimes: "
        + ", ".join(
            f"{runtime.name}={'yes' if runtime.present else 'no'}" for runtime in report.js_runtimes
        ),
        f"asr: {report.asr.backend} (supported={report.asr.supported}, status={report.asr.status})",
        f"captions: available={report.captions.available}, "
        f"proxy_configured={report.captions.proxy_configured}",
        f"proxy: mode={report.proxy.mode}, configured={report.proxy.configured}, "
        f"valid={report.proxy.valid}",
        f"proxy endpoint: {report.proxy.endpoint or '(none)'}",
    ]
    for note in report.proxy.notes:
        lines.append(f"proxy note: {note}")
    if report.proxy.probe is not None:
        probe = report.proxy.probe
        lines.append(
            f"proxy probe: attempted={probe.attempted}, reachable={probe.reachable} "
            f"— {probe.detail}"
        )
    for warning in report.warnings:
        lines.append(f"warning: {warning}")
    return "\n".join(lines)
