"""Timeline sidecar tests (round-4 M1, step 3).

Pins the ``<note-stem>.timeline.json`` sidecar written next to every newly
written note when ``emit_timeline`` is True (the default): schema shape,
atomic write (tempfile.mkstemp + os.replace, no leftover temp files),
chapter parity with the note, and compatibility with the downstream
crucible consumer contract (re-implemented here read-only; no cross-package
imports). Cache hits do not rewrite the sidecar.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from yt_md.models import Segment
from yt_md.pipeline import TranscribeOptions, Transcriber
from ytmd_testkit import (
    VIDEO_ID,
    FakeCaptionProvider,
    FakeMediaExtractor,
    FakeWhisperBackend,
    make_caption_result,
    make_metadata,
    make_workspace,
)


def make_timeline_transcriber(
    workspace: Path, caption_segments: list[Segment] | None = None
) -> Transcriber:
    return Transcriber(
        caption_provider=FakeCaptionProvider(
            result=(
                make_caption_result(caption_segments)
                if caption_segments is not None
                else make_caption_result()
            )
        ),
        media_extractor=FakeMediaExtractor(metadata=make_metadata()),
        whisper_backend=FakeWhisperBackend(),
        env={"YT_MD_WORKSPACE": str(workspace)},
        cwd=workspace,
    )


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    return make_workspace(tmp_path)


def sidecar_path_for(note_path: Path) -> Path:
    return note_path.parent / f"{note_path.stem}.timeline.json"


def read_sidecar(note_path: Path) -> dict[str, Any]:
    return json.loads(sidecar_path_for(note_path).read_text(encoding="utf-8"))


def test_sidecar_written_on_fresh_transcribe(workspace: Path) -> None:
    result = make_timeline_transcriber(workspace).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    note_path = Path(result.output_path)
    sidecar = sidecar_path_for(note_path)
    assert sidecar.is_file()
    data = read_sidecar(note_path)
    assert data["schema_version"] == "1.0"
    assert data["video_id"] == VIDEO_ID
    assert data["source_url"] == f"https://www.youtube.com/watch?v={VIDEO_ID}"
    assert data["quality_status"] == "pass"
    assert data["keyframes"] == []
    assert isinstance(data["chapters"], list) and data["chapters"]
    for entry in data["chapters"]:
        assert set(entry) == {"title", "start_seconds"}
        assert isinstance(entry["title"], str) and entry["title"]
        assert isinstance(entry["start_seconds"], (int, float))
        assert not isinstance(entry["start_seconds"], bool)


def test_sidecar_chapters_match_the_note_chapters(workspace: Path) -> None:
    result = make_timeline_transcriber(workspace).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    data = read_sidecar(Path(result.output_path))
    note_chapters = [(chapter.title, chapter.start_seconds) for chapter in result.chapters]
    sidecar_chapters = [(entry["title"], entry["start_seconds"]) for entry in data["chapters"]]
    assert sidecar_chapters == note_chapters


def test_sidecar_satisfies_the_crucible_consumer_contract(workspace: Path) -> None:
    """Read-only re-implementation of the downstream crucible.enrich
    _load_timeline validation (no cross-package import): schema_version
    "1.0", matching video_id, chapters as objects with a string title and a
    numeric (non-bool) start_seconds."""
    result = make_timeline_transcriber(workspace).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    data = read_sidecar(Path(result.output_path))
    assert data.get("schema_version") == "1.0"
    timeline_video = data.get("video_id")
    assert timeline_video is None or timeline_video == VIDEO_ID
    raw_chapters = data.get("chapters")
    assert isinstance(raw_chapters, list)
    for entry in raw_chapters:
        assert isinstance(entry, dict)
        title = entry.get("title")
        start = entry.get("start_seconds")
        assert isinstance(title, str)
        assert not isinstance(start, bool) and isinstance(start, (int, float))


def test_no_sidecar_when_emit_timeline_is_false(workspace: Path) -> None:
    result = make_timeline_transcriber(workspace).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", emit_timeline=False)
    )
    note_path = Path(result.output_path)
    assert note_path.is_file()
    assert not sidecar_path_for(note_path).exists()


def test_sidecar_write_is_atomic(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replace_calls: list[tuple[str, str]] = []
    real_replace = os.replace

    def _spy(src: str, dst: str) -> None:
        replace_calls.append((str(src), str(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _spy)
    result = make_timeline_transcriber(workspace).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    sidecar = sidecar_path_for(Path(result.output_path))
    assert any(dst == str(sidecar) for _src, dst in replace_calls)
    leftovers = [path.name for path in sidecar.parent.iterdir() if path.suffix == ".tmp"]
    assert leftovers == []


def test_cache_hit_does_not_rewrite_the_sidecar(workspace: Path) -> None:
    """The sidecar belongs to newly written notes; a cache hit leaves the
    directory untouched (a deleted sidecar is not recreated)."""
    transcriber = make_timeline_transcriber(workspace)
    options = TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    first = transcriber.transcribe(options)
    sidecar = sidecar_path_for(Path(first.output_path))
    assert sidecar.is_file()
    sidecar.unlink()
    second = transcriber.transcribe(options)
    assert second.cache_hit is True
    assert not sidecar.exists()


def test_sidecar_quality_status_reflects_the_gate(workspace: Path) -> None:
    phrase = "welcome back everyone today we learn"
    looped = [Segment(start=0.0, end=30.0, text=" ".join([phrase] * 4))]
    result = make_timeline_transcriber(workspace, looped).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    assert result.quality_status == "warning"
    data = read_sidecar(Path(result.output_path))
    assert data["quality_status"] == "warning"


# --- Round-4 M1 surface tests: MCP params, doctor probe, manifest -------------
# (test_mcp_contract.py and test_doctor.py are outside this change's file
# allowlist, so the new-surface assertions live here.)


def test_yt_transcribe_mcp_tool_exposes_quality_and_timeline_params() -> None:
    import inspect

    from yt_md import mcp_server

    signature = inspect.signature(mcp_server.yt_transcribe)
    assert signature.parameters["allow_low_quality"].default is False
    assert signature.parameters["emit_timeline"].default is True


def test_doctor_reports_tesseract_availability(monkeypatch: pytest.MonkeyPatch) -> None:
    from yt_md.doctor import run_doctor

    monkeypatch.setattr(
        "shutil.which", lambda name: "/usr/bin/tesseract" if name == "tesseract" else None
    )
    assert run_doctor(env={}).tesseract_available is True
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert run_doctor(env={}).tesseract_available is False


def test_vitool_manifest_declares_tesseract_optional_binary() -> None:
    import tomllib

    from ytmd_testkit import REPO_ROOT

    manifest = tomllib.loads(
        (REPO_ROOT / "packages" / "yt-md" / "vitool.toml").read_text(encoding="utf-8")
    )
    binaries = manifest["runtime"]["system_dependencies"]["optional_binaries"]
    by_name = {entry["name"]: entry for entry in binaries}
    assert "tesseract" in by_name
    assert by_name["tesseract"]["check_cmd"] == ["tesseract", "--version"]
    # The pre-existing binaries are untouched.
    assert "ffmpeg" in by_name and "deno" in by_name


# --- Round-4 M1 step 8: keyframes module ---------------------------------------


DHASH_BYTES = 9 * 8  # 9x8 grayscale rawvideo frame


def flat_frame(value: int = 128) -> bytes:
    return bytes([value] * DHASH_BYTES)


def decreasing_frame() -> bytes:
    """Every row strictly decreasing left-to-right -> all 64 dhash bits set."""
    row = bytes([200, 180, 160, 140, 120, 100, 80, 60, 40])
    return row * 8


class FakeFrameSource:
    """FrameSource seam fake: programmed (timestamp, frame) pairs."""

    def __init__(self, frames: list[tuple[float, bytes]]) -> None:
        self._frames = frames

    def frames(self, source: str) -> object:
        return iter(self._frames)


class FakeOcrEngine:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[tuple[str, float]] = []

    def ocr(self, source: str, timestamp_seconds: float) -> str:
        self.calls.append((source, timestamp_seconds))
        return self.text


def test_dhash64_all_equal_pixels_is_zero() -> None:
    from yt_md.keyframes import dhash64

    assert dhash64(flat_frame()) == 0


def test_dhash64_decreasing_rows_sets_all_64_bits() -> None:
    from yt_md.keyframes import dhash64

    assert dhash64(decreasing_frame()) == 2**64 - 1


def test_dhash64_matches_independent_bit_recomputation() -> None:
    """Recompute the hash from the documented definition (row-major, first
    comparison is the most significant bit, bit set iff left > right)."""
    from yt_md.keyframes import dhash64

    frame = bytes((index * 37 + 11) % 256 for index in range(DHASH_BYTES))
    expected = 0
    for row in range(8):
        for col in range(8):
            left = frame[row * 9 + col]
            right = frame[row * 9 + col + 1]
            expected = (expected << 1) | (1 if left > right else 0)
    assert dhash64(frame) == expected


def test_dhash64_rejects_wrong_length() -> None:
    from yt_md.keyframes import dhash64

    with pytest.raises(ValueError):
        dhash64(bytes(10))


def test_hamming_distance() -> None:
    from yt_md.keyframes import hamming_distance

    assert hamming_distance(0, 0) == 0
    assert hamming_distance(0, 2**64 - 1) == 64
    assert hamming_distance(0b1010, 0b0101) == 4


def test_extractor_keeps_first_frame_and_detects_scene_changes() -> None:
    from yt_md.keyframes import DhashKeyframeExtractor

    source = FakeFrameSource(
        [
            (0.0, flat_frame()),
            (1.0, flat_frame()),
            (2.0, decreasing_frame()),
            (3.0, decreasing_frame()),
        ]
    )
    keyframes = DhashKeyframeExtractor(source).extract(  # type: ignore[arg-type]
        "input.mp4", scene_threshold=0.30, max_keyframes=40
    )
    assert [keyframe.timestamp_seconds for keyframe in keyframes] == [0.0, 2.0]
    assert keyframes[0].dhash == 0
    assert keyframes[1].dhash == 2**64 - 1


def test_extractor_threshold_is_strictly_greater() -> None:
    """A normalized distance equal to the threshold is NOT a scene change."""
    from yt_md.keyframes import DhashKeyframeExtractor

    source = FakeFrameSource([(0.0, flat_frame()), (1.0, decreasing_frame())])
    # distance 64/64 = 1.0 is not > 1.0 -> only the first frame is kept.
    keyframes = DhashKeyframeExtractor(source).extract(  # type: ignore[arg-type]
        "input.mp4", scene_threshold=1.0, max_keyframes=40
    )
    assert len(keyframes) == 1
    # distance 0 is not > 0.0 -> identical frames never retrigger.
    same = FakeFrameSource([(0.0, flat_frame()), (1.0, flat_frame())])
    keyframes = DhashKeyframeExtractor(same).extract(  # type: ignore[arg-type]
        "input.mp4", scene_threshold=0.0, max_keyframes=40
    )
    assert len(keyframes) == 1


def test_extractor_respects_max_keyframes() -> None:
    from yt_md.keyframes import DhashKeyframeExtractor

    alternating = [
        (float(index), decreasing_frame() if index % 2 else flat_frame()) for index in range(10)
    ]
    keyframes = DhashKeyframeExtractor(FakeFrameSource(alternating)).extract(  # type: ignore[arg-type]
        "input.mp4", scene_threshold=0.30, max_keyframes=3
    )
    assert len(keyframes) == 3


# Obviously-fake fixture secrets (never real credentials). Built by
# concatenation so the repo secret scanner does not flag the literals —
# the same pattern as packages/vitools-core/tests/test_validate_rules.py.
_FAKE_SK = "sk-" + "abc123def456ghi"
_FAKE_GHP = "ghp_" + "abcdefghijklmnopqrstuvwxyz0123456789"
_FAKE_PAT = "github_pat" + "_11ABCDEFG0123456789_abcdefghij"
_FAKE_AKIA = "AKIA" + "IOSFODNN7EXAMPLE"
_FAKE_AIZA = "AIZA" + "SYDUMMYKEY1234567890abcdefghij"
_FAKE_BEARER = "eyJhbGciOiJIUzI1NiJ9" + ".token"
_FAKE_PEM = (
    "-----BEGIN " + "PRIVATE KEY-----\n" + "MIIBVwIBADAN\n" + "-----END " + "PRIVATE KEY-----"
)


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        (f"key {_FAKE_SK} here", _FAKE_SK),
        (f"token {_FAKE_GHP} end", _FAKE_GHP),
        (f"pat {_FAKE_PAT} end", _FAKE_PAT),
        (f"aws {_FAKE_AKIA} end", _FAKE_AKIA),
        (f"google {_FAKE_AIZA} end", _FAKE_AIZA),
        (f"auth Bearer {_FAKE_BEARER} end", _FAKE_BEARER),
        (f"pem {_FAKE_PEM} end", "MIIBVwIBADAN"),
    ],
)
def test_redact_secrets_replaces_known_patterns(text: str, secret: str) -> None:
    from yt_md.keyframes import redact_secrets

    redacted = redact_secrets(text)
    assert secret not in redacted
    assert "[REDACTED_SECRET]" in redacted


def test_redact_secrets_keeps_bearer_scheme_word() -> None:
    from yt_md.keyframes import redact_secrets

    assert redact_secrets("Bearer abc123") == "Bearer [REDACTED_SECRET]"


def test_redact_secrets_leaves_clean_text_unchanged() -> None:
    from yt_md.keyframes import redact_secrets

    assert redact_secrets("hello world, nothing sensitive here") == (
        "hello world, nothing sensitive here"
    )


def test_extract_keyframes_with_ocr_redacts_secrets() -> None:
    from yt_md.keyframes import Keyframe, extract_keyframes

    class FakeExtractor:
        def extract(
            self, source: str, *, scene_threshold: float, max_keyframes: int
        ) -> list[Keyframe]:
            return [Keyframe(timestamp_seconds=0.0, dhash=123)]

    ocr = FakeOcrEngine(f"api key {_FAKE_SK} here")
    keyframes = extract_keyframes(
        FakeExtractor(),  # type: ignore[arg-type]
        "input.mp4",
        ocr_engine=ocr,  # type: ignore[arg-type]
        ocr_keyframes=True,
    )
    assert keyframes[0].ocr_text == "api key [REDACTED_SECRET] here"
    assert ocr.calls == [("input.mp4", 0.0)]

    keyframes = extract_keyframes(
        FakeExtractor(),  # type: ignore[arg-type]
        "input.mp4",
        ocr_engine=ocr,  # type: ignore[arg-type]
        ocr_keyframes=False,
    )
    assert keyframes[0].ocr_text == ""


def test_require_ffmpeg_raises_missing_ffmpeg_when_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from yt_md.errors import YtMdError
    from yt_md.keyframes import require_ffmpeg

    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(YtMdError) as excinfo:
        require_ffmpeg()
    assert excinfo.value.code == "YT_MISSING_FFMPEG"
    assert excinfo.value.exit_code == 6


def test_require_ffmpeg_returns_path_when_present(monkeypatch: pytest.MonkeyPatch) -> None:
    from yt_md.keyframes import require_ffmpeg

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/ffmpeg")
    assert require_ffmpeg() == "/usr/bin/ffmpeg"


def test_ffmpeg_frame_source_raises_when_ffmpeg_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    from yt_md.errors import YtMdError
    from yt_md.keyframes import FfmpegFrameSource

    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(YtMdError) as excinfo:
        FfmpegFrameSource()
    assert excinfo.value.code == "YT_MISSING_FFMPEG"


def test_ffmpeg_frame_source_decodes_rawvideo_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ffmpeg seam runs an argument-list subprocess with a timeout and
    chunks the rawvideo stdout into 9x8 grayscale frames."""
    from yt_md.keyframes import FfmpegFrameSource

    captured: dict[str, object] = {}

    class _Completed:
        returncode = 0
        stdout = bytes(DHASH_BYTES * 2)
        stderr = b""

    def fake_run(command: object, **kwargs: object) -> object:
        captured["command"] = command
        captured["kwargs"] = kwargs
        return _Completed()

    monkeypatch.setattr("subprocess.run", fake_run)
    source = FfmpegFrameSource(ffmpeg_path="/fake/ffmpeg", fps=2.0)
    frames = list(source.frames("input.mp4"))
    assert len(frames) == 2
    assert frames[0][0] == 0.0
    assert frames[1][0] == 0.5
    assert all(len(frame) == DHASH_BYTES for _ts, frame in frames)
    command = captured["command"]
    assert isinstance(command, list) and command[0] == "/fake/ffmpeg"
    assert "rawvideo" in command and "gray" in command
    assert any("scale=9:8" in str(part) for part in command)
    kwargs = captured["kwargs"]
    assert isinstance(kwargs, dict) and kwargs.get("timeout", 0) > 0
    assert kwargs.get("shell", False) is False


def test_ffmpeg_frame_source_raises_on_decode_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    from yt_md.errors import YtMdError
    from yt_md.keyframes import FfmpegFrameSource

    class _Completed:
        returncode = 1
        stdout = b""
        stderr = b"boom"

    monkeypatch.setattr("subprocess.run", lambda command, **kwargs: _Completed())
    source = FfmpegFrameSource(ffmpeg_path="/fake/ffmpeg")
    with pytest.raises(YtMdError):
        list(source.frames("input.mp4"))


def test_pipeline_keyframes_without_ffmpeg_fails_fast(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """extract_keyframes=True without ffmpeg raises exit 6 BEFORE any
    provider call (no metadata fetch, no note written)."""
    from yt_md.errors import YtMdError

    transcriber = make_timeline_transcriber(workspace)
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(YtMdError) as excinfo:
        transcriber.transcribe(
            TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", extract_keyframes=True)
        )
    assert excinfo.value.code == "YT_MISSING_FFMPEG"
    assert excinfo.value.exit_code == 6
    assert list(workspace.rglob("*.md")) == []


def test_pipeline_keyframes_with_ffmpeg_present_proceeds(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/ffmpeg")
    result = make_timeline_transcriber(workspace).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", extract_keyframes=True)
    )
    assert result.cache_hit is False
    assert Path(result.output_path).is_file()
