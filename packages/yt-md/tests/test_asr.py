"""Tier 3 ASR dispatch tests (offline; Whisper libraries faked via sys.modules).

The lazy ``import mlx_whisper`` inside the dispatch resolves through
``sys.modules``, so a fake module injected with monkeypatch.setitem drives
the real code path without the heavy dependency or any model download.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from yt_md.asr import LocalWhisperBackend
from yt_md.errors import YtMdError


def make_mlx_backend(monkeypatch: pytest.MonkeyPatch, result: Any) -> LocalWhisperBackend:
    """A darwin/arm64 backend whose mlx_whisper.transcribe returns ``result``."""
    fake_module = SimpleNamespace(transcribe=lambda *args, **kwargs: result)
    monkeypatch.setitem(sys.modules, "mlx_whisper", fake_module)
    return LocalWhisperBackend(platform="darwin", machine="arm64")


def test_mlx_malformed_segment_fields_map_to_asr_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Malformed mlx-whisper output must not escape as an internal error (Task 2c).

    Regression: the segment parsing sat outside the try guard, so a
    non-numeric "start" raised ValueError out of transcribe (CLI exit 1)
    instead of YT_ASR_FAILED.
    """
    backend = make_mlx_backend(
        monkeypatch, {"segments": [{"start": "not-a-number", "end": 1.0, "text": "hi"}]}
    )
    wav = tmp_path / "audio.wav"
    wav.write_bytes(b"RIFFfake")
    with pytest.raises(YtMdError) as excinfo:
        backend.transcribe(wav, None, None)
    assert excinfo.value.code == "YT_ASR_FAILED"


def test_mlx_non_dict_result_maps_to_asr_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A non-dict transcription result must map to YT_ASR_FAILED, not AttributeError."""
    backend = make_mlx_backend(monkeypatch, None)  # result.get -> AttributeError
    wav = tmp_path / "audio.wav"
    wav.write_bytes(b"RIFFfake")
    with pytest.raises(YtMdError) as excinfo:
        backend.transcribe(wav, None, None)
    assert excinfo.value.code == "YT_ASR_FAILED"
