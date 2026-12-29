"""Quality gate unit tests (round-4 M1, step 2).

Pins the Option-A semantics agreed with the orchestrating session: repetition
requires BACK-TO-BACK consecutive repeats of a normalized 4-12 word phrase
(>=4 times), or consecutive repeats covering >50% of the words in a 30s
window; coverage uses the internal gap rule plus internal density (sum of
segment durations over the first-to-last segment span) guarded by
duration >= 180s; ultra-low lexical density fails long videos with <5 words.

The critical regression test is test_standard_testkit_fixture_passes: the
shared ytmd_testkit fixture (12 short segments over a 3600s metadata
duration) must NOT trip the gate, because dozens of pre-existing pipeline
tests in files outside this change's allowlist build on it.
"""

from __future__ import annotations

import dataclasses

import pytest
from yt_md.models import Segment
from yt_md.quality import QualityReport, assess_transcript_quality
from ytmd_testkit import make_segments


def seg(start: float, end: float, text: str) -> Segment:
    return Segment(start=start, end=end, text=text)


def varied_segments(count: int = 30, step: float = 10.0, length: float = 9.0) -> list[Segment]:
    """Dense, lexically varied segments: no repetition, no gaps, full coverage."""
    words = [
        "alpha",
        "bravo",
        "charlie",
        "delta",
        "echo",
        "foxtrot",
        "golf",
        "hotel",
        "india",
        "juliet",
        "kilo",
        "lima",
    ]
    return [
        seg(
            start=i * step,
            end=i * step + length,
            text=" ".join(words[(i + offset) % len(words)] for offset in range(6))
            + f" segment{i}",
        )
        for i in range(count)
    ]


# --- Clean transcripts pass -------------------------------------------------


def test_clean_dense_transcript_passes() -> None:
    report = assess_transcript_quality(varied_segments(), duration_seconds=300, tier="captions_manual")
    assert report.status == "pass"
    assert report.warnings == []


def test_standard_testkit_fixture_passes_on_caption_tier() -> None:
    """Regression: the shared fixture must not trip the gate (Option A)."""
    report = assess_transcript_quality(make_segments(), duration_seconds=3600, tier="captions_manual")
    assert report.status == "pass"
    assert report.warnings == []


def test_standard_testkit_fixture_passes_on_asr_tier() -> None:
    """Regression: same fixture on an ASR tier (repetition would fail there)."""
    report = assess_transcript_quality(
        make_segments(), duration_seconds=3600, tier="asr_faster_whisper"
    )
    assert report.status == "pass"
    assert report.warnings == []


def test_report_is_a_frozen_dataclass() -> None:
    report = QualityReport(status="pass", warnings=[])
    with pytest.raises(dataclasses.FrozenInstanceError):
        report.status = "fail"  # type: ignore[misc]


# --- (a) Repetition loops ----------------------------------------------------


PHRASE = "welcome back everyone today we learn"  # 6 words


def looped_segment(phrase: str = PHRASE, repeats: int = 4) -> Segment:
    return seg(start=0.0, end=30.0, text=" ".join([phrase] * repeats))


@pytest.mark.parametrize("tier", ["asr_mlx_whisper", "asr_faster_whisper"])
def test_consecutive_repeat_loop_fails_on_asr_tiers(tier: str) -> None:
    """Clause (i): the same 4-12 word phrase repeated >=4 times back-to-back."""
    report = assess_transcript_quality([looped_segment()], duration_seconds=30, tier=tier)  # type: ignore[arg-type]
    assert report.status == "fail"
    assert any("repetition" in warning for warning in report.warnings)


@pytest.mark.parametrize(
    "tier", ["captions_manual", "captions_generated", "captions_translated"]
)
def test_consecutive_repeat_loop_warns_on_caption_tiers(tier: str) -> None:
    report = assess_transcript_quality([looped_segment()], duration_seconds=30, tier=tier)  # type: ignore[arg-type]
    assert report.status == "warning"
    assert any("repetition" in warning for warning in report.warnings)


def test_three_back_to_back_repeats_do_not_fire_clause_one() -> None:
    """3x back-to-back is below the >=4 clause-(i) threshold and does not
    dominate any 30s window when embedded in varied speech."""
    segments = varied_segments(count=12, step=5.0, length=4.0)
    segments.insert(5, seg(start=25.0, end=29.0, text=" ".join([PHRASE] * 3)))
    report = assess_transcript_quality(segments, duration_seconds=120, tier="asr_faster_whisper")
    assert report.status == "pass"
    assert report.warnings == []


def test_window_dominated_by_consecutive_repeats_fires_clause_two() -> None:
    """Clause (ii): no single run reaches 4x, but consecutive repeats cover
    >50% of the words in a 30s window."""
    phrase_a = "one two three four five"
    phrase_b = "six seven eight nine ten"
    looped = " ".join([phrase_a] * 3 + [phrase_b] * 3 + [phrase_a] * 3 + [phrase_b] * 3)
    report = assess_transcript_quality(
        [seg(start=0.0, end=30.0, text=looped)],
        duration_seconds=30,
        tier="asr_faster_whisper",
    )
    assert report.status == "fail"
    assert any("window" in warning for warning in report.warnings)


def test_window_dominated_by_repeats_warns_on_caption_tier() -> None:
    phrase_a = "one two three four five"
    phrase_b = "six seven eight nine ten"
    looped = " ".join([phrase_a] * 3 + [phrase_b] * 3 + [phrase_a] * 3 + [phrase_b] * 3)
    report = assess_transcript_quality(
        [seg(start=0.0, end=30.0, text=looped)],
        duration_seconds=30,
        tier="captions_manual",
    )
    assert report.status == "warning"


def test_repetition_detection_is_case_and_punctuation_insensitive() -> None:
    """Normalization lowercases and strips punctuation before matching."""
    text = " ".join(["Welcome, back! Everyone... today; we learn"] * 4)
    report = assess_transcript_quality(
        [seg(start=0.0, end=30.0, text=text)], duration_seconds=30, tier="asr_faster_whisper"
    )
    assert report.status == "fail"


# --- (b) Timestamp coverage dropouts -----------------------------------------


def test_internal_gap_over_120s_warns() -> None:
    segments = [
        seg(start=0.0, end=10.0, text="alpha bravo charlie delta echo foxtrot"),
        seg(start=140.0, end=150.0, text="golf hotel india juliet kilo lima"),
    ]
    report = assess_transcript_quality(segments, duration_seconds=150, tier="captions_manual")
    assert report.status == "warning"
    assert any("gap" in warning for warning in report.warnings)


def test_internal_gap_exactly_120s_does_not_warn() -> None:
    segments = [
        seg(start=0.0, end=10.0, text="alpha bravo charlie delta echo foxtrot"),
        seg(start=130.0, end=140.0, text="golf hotel india juliet kilo lima"),
    ]
    report = assess_transcript_quality(segments, duration_seconds=140, tier="captions_manual")
    assert report.status == "pass"


def test_low_internal_density_warns_when_duration_at_least_180s() -> None:
    """covered 20s over a 70s spoken span = 29% -> warning (>=20%, <50%)."""
    segments = [
        seg(start=0.0, end=10.0, text="alpha bravo charlie delta echo foxtrot"),
        seg(start=60.0, end=70.0, text="golf hotel india juliet kilo lima"),
    ]
    report = assess_transcript_quality(segments, duration_seconds=200, tier="captions_manual")
    assert report.status == "warning"
    assert any("cover" in warning for warning in report.warnings)


def test_very_low_internal_density_fails_when_duration_at_least_180s() -> None:
    """covered 20s over a 210s spoken span = 10% -> fail (<20%)."""
    segments = [
        seg(start=0.0, end=10.0, text="alpha bravo charlie delta echo foxtrot"),
        seg(start=200.0, end=210.0, text="golf hotel india juliet kilo lima"),
    ]
    report = assess_transcript_quality(segments, duration_seconds=210, tier="captions_manual")
    assert report.status == "fail"
    assert any("cover" in warning for warning in report.warnings)


def test_density_check_is_skipped_below_180s_duration() -> None:
    """The same sparse layout passes when the video is shorter than 180s
    (gap stays under 120s so nothing else fires)."""
    segments = [
        seg(start=0.0, end=10.0, text="alpha bravo charlie delta echo foxtrot"),
        seg(start=100.0, end=110.0, text="golf hotel india juliet kilo lima"),
    ]
    report = assess_transcript_quality(segments, duration_seconds=150, tier="captions_manual")
    assert report.status == "pass"
    assert report.warnings == []


def test_dense_coverage_at_least_180s_passes() -> None:
    report = assess_transcript_quality(varied_segments(), duration_seconds=300, tier="captions_manual")
    assert report.status == "pass"


# --- (c) Ultra-low lexical density --------------------------------------------


def test_ultra_low_word_count_fails_on_long_video() -> None:
    report = assess_transcript_quality(
        [seg(start=0.0, end=10.0, text="hello world")],
        duration_seconds=120,
        tier="captions_manual",
    )
    assert report.status == "fail"
    assert any("words" in warning for warning in report.warnings)


def test_exactly_five_words_passes_the_lexical_check() -> None:
    report = assess_transcript_quality(
        [seg(start=0.0, end=10.0, text="one two three four five")],
        duration_seconds=120,
        tier="captions_manual",
    )
    assert report.status == "pass"


def test_lexical_check_is_skipped_below_60s_duration() -> None:
    report = assess_transcript_quality(
        [seg(start=0.0, end=10.0, text="hello world")],
        duration_seconds=30,
        tier="captions_manual",
    )
    assert report.status == "pass"


def test_empty_segments_fail_lexical_check_on_long_video() -> None:
    report = assess_transcript_quality([], duration_seconds=120, tier="captions_manual")
    assert report.status == "fail"


# --- Aggregation ---------------------------------------------------------------


def test_fail_dominates_warning() -> None:
    """A lexical fail plus a gap warning aggregates to fail, keeping both
    messages in the warnings list."""
    segments = [
        seg(start=0.0, end=10.0, text="hello world"),
        seg(start=200.0, end=210.0, text="again here"),
    ]
    report = assess_transcript_quality(segments, duration_seconds=210, tier="captions_manual")
    assert report.status == "fail"
    assert len(report.warnings) >= 2
