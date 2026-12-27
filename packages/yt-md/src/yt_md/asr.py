"""Tier 3 local Whisper ASR dispatch (RFC Section 4.2, Stage 4).

- macOS arm64: ``mlx_whisper.transcribe`` with default model
  ``mlx-community/whisper-large-v3-turbo``.
- All other non-macOS platforms: lazy ``faster_whisper.WhisperModel`` with
  ``compute_type="int8"``, ``beam_size=5``, VAD filtering, and a
  materialized segments generator.
- Intel macOS (darwin but not arm64): local transcription is unsupported
  (onnxruntime ships no Intel macOS wheel); captions still work.

Whisper libraries are imported lazily inside the dispatch functions
(correction 16). Model files are downloaded by the libraries on first use;
this module never downloads anything itself.
"""

from __future__ import annotations

import importlib.util
import platform as platform_module
import sys
from pathlib import Path
from typing import Literal, Protocol

from yt_md.errors import YtMdError
from yt_md.models import AsrResult, Segment

MLX_DEFAULT_MODEL = "mlx-community/whisper-large-v3-turbo"
FASTER_WHISPER_DEFAULT_MODEL = "large-v3-turbo"

#: VAD parameters per RFC Section 4.2 Stage 4.
VAD_PARAMETERS: dict[str, int] = {"min_silence_duration_ms": 500, "speech_pad_ms": 400}

#: Tri-state speech-extra probe result (round-2 M2): the platform backend's
#: library is importable, absent (the [asr] extra was not installed), or the
#: platform has no backend at all (Intel macOS).
SpeechStatus = Literal["installed", "not_installed", "unsupported_platform"]


class WhisperBackend(Protocol):
    """Seam for Tier 3 local ASR (fakeable in offline tests)."""

    def transcribe(self, wav_path: Path, model_id: str | None, language: str | None) -> AsrResult:
        """Transcribe the WAV file or raise YtMdError (YT_ASR_FAILED)."""
        ...

    def speech_status(self) -> SpeechStatus:
        """Tri-state probe of the platform backend library (round-2 M2).

        Used by the pipeline's pre-download check (YT_ASR_NOT_INSTALLED) and
        by yt_doctor. Never imports the heavy library itself.
        """
        ...


def asr_backend_for_platform(platform: str, machine: str) -> str:
    """Return 'mlx-whisper', 'faster-whisper', or 'unsupported'."""
    if platform == "darwin":
        return "mlx-whisper" if machine == "arm64" else "unsupported"
    return "faster-whisper"


def speech_module_for_backend(backend: str) -> str | None:
    """The importable top-level module for a backend (None when unsupported)."""
    if backend == "mlx-whisper":
        return "mlx_whisper"
    if backend == "faster-whisper":
        return "faster_whisper"
    return None


def probe_speech_status(platform: str, machine: str) -> SpeechStatus:
    """Probe the speech extra without importing the heavy library (round-2 M2).

    Uses ``importlib.util.find_spec`` on the platform-appropriate backend
    module. Intel macOS has no backend module at all and reports
    ``unsupported_platform`` regardless of what is installed.
    """
    module = speech_module_for_backend(asr_backend_for_platform(platform, machine))
    if module is None:
        return "unsupported_platform"
    try:
        found = importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        found = False
    return "installed" if found else "not_installed"


def default_model_for_backend(backend: str) -> str | None:
    """The default Whisper model id for a backend (None when unsupported)."""
    if backend == "mlx-whisper":
        return MLX_DEFAULT_MODEL
    if backend == "faster-whisper":
        return FASTER_WHISPER_DEFAULT_MODEL
    return None


class LocalWhisperBackend:
    """WhisperBackend dispatching on platform/architecture."""

    def __init__(self, platform: str | None = None, machine: str | None = None) -> None:
        self._platform = platform if platform is not None else sys.platform
        self._machine = machine if machine is not None else platform_module.machine()

    @property
    def backend(self) -> str:
        """The ASR backend for this platform ('mlx-whisper'/'faster-whisper'/'unsupported')."""
        return asr_backend_for_platform(self._platform, self._machine)

    def speech_status(self) -> SpeechStatus:
        """Tri-state probe of this platform's backend library (round-2 M2)."""
        return probe_speech_status(self._platform, self._machine)

    def transcribe(self, wav_path: Path, model_id: str | None, language: str | None) -> AsrResult:
        """Dispatch to the platform backend; raise YT_ASR_FAILED on failure."""
        backend = self.backend
        if backend == "mlx-whisper":
            return self._transcribe_mlx(wav_path, model_id, language)
        if backend == "faster-whisper":
            return self._transcribe_faster_whisper(wav_path, model_id, language)
        raise YtMdError.asr_failed(
            "local ASR is not supported on Intel macOS (onnxruntime ships no "
            "Intel macOS wheel); use max_tier='captions' instead"
        )

    def _transcribe_mlx(
        self, wav_path: Path, model_id: str | None, language: str | None
    ) -> AsrResult:
        import mlx_whisper  # lazy import; see mypy overrides in root pyproject.toml

        model = model_id or MLX_DEFAULT_MODEL
        try:
            result = mlx_whisper.transcribe(
                str(wav_path),
                path_or_hf_repo=model,
                language=language,
                word_timestamps=False,
            )
            # Parse INSIDE the try (like the faster-whisper path): malformed
            # library output must map to YT_ASR_FAILED, never escape as an
            # internal error (round-2 Task 2, pattern c).
            raw_segments = result.get("segments") or []
            segments = [
                Segment(
                    start=float(seg.get("start", 0.0)),
                    end=float(seg.get("end", 0.0)),
                    text=str(seg.get("text", "")),
                )
                for seg in raw_segments
                if isinstance(seg, dict)
            ]
            detected = result.get("language")
        except Exception as exc:
            raise YtMdError.asr_failed(
                f"mlx-whisper transcription failed ({type(exc).__name__})"
            ) from exc
        return AsrResult(
            segments=segments,
            model=model,
            tier="asr_mlx_whisper",
            language=str(detected) if detected else "und",
        )

    def _transcribe_faster_whisper(
        self, wav_path: Path, model_id: str | None, language: str | None
    ) -> AsrResult:
        from faster_whisper import WhisperModel  # lazy import; see mypy overrides

        model = model_id or FASTER_WHISPER_DEFAULT_MODEL
        try:
            whisper = WhisperModel(model, device="auto", compute_type="int8")
            segment_iter, info = whisper.transcribe(
                str(wav_path),
                language=language,
                beam_size=5,
                vad_filter=True,
                vad_parameters=dict(VAD_PARAMETERS),
            )
            # Materialize the lazy segments generator inside the try so
            # inference failures map to YT_ASR_FAILED as well.
            segments = [
                Segment(start=float(seg.start), end=float(seg.end), text=str(seg.text))
                for seg in segment_iter
            ]
        except Exception as exc:
            raise YtMdError.asr_failed(
                f"faster-whisper transcription failed ({type(exc).__name__})"
            ) from exc
        detected = getattr(info, "language", None)
        return AsrResult(
            segments=segments,
            model=model,
            tier="asr_faster_whisper",
            language=str(detected) if detected else "und",
        )
