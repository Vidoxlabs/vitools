"""Transcript quality gate (round-4 M1, step 2).

``assess_transcript_quality`` inspects resolved transcript segments and
returns a :class:`QualityReport` with a ``pass`` / ``warning`` / ``fail``
status plus human-readable warning messages. The pipeline raises
``YT_TRANSCRIPT_QUALITY_FAILED`` on ``fail`` unless ``allow_low_quality``
was passed; warnings propagate into the note frontmatter, the result
payload, and the ``.timeline.json`` sidecar.

Interpretation note (agreed with the orchestrating session after empirical
verification that the literal thresholds false-positive on the shared
ytmd_testkit fixture, which dozens of pre-existing tests build on):

- **Repetition loops** require BACK-TO-BACK CONSECUTIVE repeats of a
  normalized (lowercased, punctuation-stripped) 4-12 word phrase:
  - clause (i): one phrase repeated >= 4 times consecutively anywhere;
  - clause (ii): consecutive repeats (runs of >= 2 back-to-back repeats)
    covering > 50% of the words in a 30s window anchored at a segment start.
  Detected loops are ``fail`` on ASR tiers and ``warning`` on caption tiers.
- **Coverage dropouts**: an internal gap > 120s between consecutive segments
  warns (unconditional); internal density — sum of segment durations over
  the first-to-last segment span — is checked only when the video duration
  is >= 180s: < 50% warns, < 20% fails. (Density is measured against the
  spoken span, not the video duration, so a short transcript of a long video
  is not by itself a failure; the lexical rule below catches near-empty
  transcripts.)
- **Ultra-low lexical density**: fewer than 5 normalized words on a video
  with duration >= 60s fails.

Pure stdlib (``re`` + ``dataclasses``); zero new dependencies. All input
text is untrusted: messages truncate quoted transcript phrases.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from yt_md.models import ASR_TIERS, ExtractionTier, Segment

QualityStatus = Literal["pass", "warning", "fail"]

_WORD_RE = re.compile(r"[a-z0-9']+")

#: N-gram size range for repetition detection, in words.
_MIN_NGRAM_WORDS = 4
_MAX_NGRAM_WORDS = 12
#: Back-to-back repeats of one phrase required by repetition clause (i).
_CONSECUTIVE_REPEATS_REQUIRED = 4
#: Window width for repetition clause (ii), in seconds.
_WINDOW_SECONDS = 30.0
#: Share of window words that consecutive repeats must cover for clause (ii).
_WINDOW_DOMINANCE_SHARE = 0.50
#: Internal gap between consecutive segments that warns, in seconds.
_MAX_INTERNAL_GAP_SECONDS = 120.0
#: Video duration at which the internal-density check activates, in seconds.
_COVERAGE_MIN_DURATION_SECONDS = 180
_COVERAGE_WARN_DENSITY = 0.50
_COVERAGE_FAIL_DENSITY = 0.20
#: Ultra-low lexical density rule.
_LEXICAL_MIN_DURATION_SECONDS = 60
_LEXICAL_MIN_WORDS = 5
#: Quoted transcript phrases in messages are truncated to this many chars.
_QUOTED_PHRASE_MAX_CHARS = 60


@dataclass(frozen=True)
class QualityReport:
    """The outcome of one quality assessment."""

    status: QualityStatus
    warnings: list[str]


def _normalize(text: str) -> list[str]:
    """Lowercase word tokens; punctuation and case are ignored for matching."""
    return _WORD_RE.findall(text.lower())


def _quote(tokens: list[str]) -> str:
    """A truncated, single-line quote of untrusted transcript tokens."""
    phrase = " ".join(tokens)
    if len(phrase) > _QUOTED_PHRASE_MAX_CHARS:
        return phrase[: _QUOTED_PHRASE_MAX_CHARS - 3] + "..."
    return phrase


def _repeat_runs(tokens: list[str]) -> tuple[set[int], list[tuple[int, int, int]]]:
    """Find back-to-back repeat runs in the token stream.

    Returns ``(covered_indices, runs)``: the token indices belonging to any
    run, and ``(start, n, repeats)`` triples for runs of >= 2 consecutive
    repeats of an n-word phrase (``_MIN_NGRAM_WORDS <= n <= _MAX_NGRAM_WORDS``).
    A run at ``start`` with period ``n`` and ``repeats`` k means
    ``tokens[start:start+n] == tokens[start+n:start+2n] == ...`` (k times).
    """
    covered: set[int] = set()
    runs: list[tuple[int, int, int]] = []
    total = len(tokens)
    for n in range(_MIN_NGRAM_WORDS, _MAX_NGRAM_WORDS + 1):
        for start in range(0, total - 2 * n + 1):
            gram = tokens[start : start + n]
            if tokens[start + n : start + 2 * n] != gram:
                continue
            repeats = 2
            while (
                start + (repeats + 1) * n <= total
                and tokens[start + repeats * n : start + (repeats + 1) * n] == gram
            ):
                repeats += 1
            runs.append((start, n, repeats))
            covered.update(range(start, start + repeats * n))
    return covered, runs


def _repetition_findings(
    segments: list[Segment], tokens: list[str], token_times: list[float], tier: ExtractionTier
) -> list[tuple[Literal["warning", "fail"], str]]:
    """Clause (i) and clause (ii) repetition detection."""
    findings: list[tuple[Literal["warning", "fail"], str]] = []
    covered, runs = _repeat_runs(tokens)
    severity: Literal["warning", "fail"] = "fail" if tier in ASR_TIERS else "warning"

    for start, n, repeats in runs:
        if repeats >= _CONSECUTIVE_REPEATS_REQUIRED:
            findings.append(
                (
                    severity,
                    f"repetition loop: a {n}-word phrase repeats {repeats} times "
                    f"back-to-back (\"{_quote(tokens[start : start + n])}\")",
                )
            )
            break  # one clause-(i) message is enough evidence

    if not covered:
        return findings

    # Clause (ii): 30s windows anchored at each distinct segment start.
    window_starts = sorted({segment.start for segment in segments})
    for window_start in window_starts:
        window_end = window_start + _WINDOW_SECONDS
        window_indices = [
            index
            for index, time in enumerate(token_times)
            if window_start <= time < window_end
        ]
        if not window_indices:
            continue
        covered_in_window = sum(1 for index in window_indices if index in covered)
        share = covered_in_window / len(window_indices)
        if share > _WINDOW_DOMINANCE_SHARE:
            findings.append(
                (
                    severity,
                    f"repetition loop: consecutive repeats cover {share:.0%} of the "
                    f"words in a {int(_WINDOW_SECONDS)}s window",
                )
            )
            break  # one clause-(ii) message is enough evidence
    return findings


def _coverage_findings(
    segments: list[Segment], duration_seconds: int
) -> list[tuple[Literal["warning", "fail"], str]]:
    """Internal gap and internal-density dropout detection."""
    findings: list[tuple[Literal["warning", "fail"], str]] = []
    ordered = sorted(segments, key=lambda segment: (segment.start, segment.end))

    max_gap = 0.0
    for previous, current in zip(ordered, ordered[1:]):
        max_gap = max(max_gap, current.start - previous.end)
    if max_gap > _MAX_INTERNAL_GAP_SECONDS:
        findings.append(
            (
                "warning",
                f"timestamp gap of {max_gap:.0f}s between consecutive segments "
                f"exceeds {_MAX_INTERNAL_GAP_SECONDS:.0f}s",
            )
        )

    if duration_seconds >= _COVERAGE_MIN_DURATION_SECONDS and ordered:
        first_start = ordered[0].start
        last_end = max(segment.end for segment in ordered)
        span = last_end - first_start
        covered_seconds = sum(max(0.0, segment.end - segment.start) for segment in ordered)
        density = min(1.0, covered_seconds / span) if span > 0 else 1.0
        if density < _COVERAGE_FAIL_DENSITY:
            findings.append(
                (
                    "fail",
                    f"segments cover only {density:.0%} of the spoken span "
                    f"(below {_COVERAGE_FAIL_DENSITY:.0%})",
                )
            )
        elif density < _COVERAGE_WARN_DENSITY:
            findings.append(
                (
                    "warning",
                    f"segments cover only {density:.0%} of the spoken span "
                    f"(below {_COVERAGE_WARN_DENSITY:.0%})",
                )
            )
    return findings


def assess_transcript_quality(
    segments: list[Segment], duration_seconds: int, tier: ExtractionTier
) -> QualityReport:
    """Assess resolved transcript segments; see the module docstring for the
    exact detection rules and their agreed interpretation."""
    tokens: list[str] = []
    token_times: list[float] = []
    for segment in segments:
        segment_tokens = _normalize(segment.text)
        tokens.extend(segment_tokens)
        token_times.extend([segment.start] * len(segment_tokens))

    findings: list[tuple[Literal["warning", "fail"], str]] = []
    findings.extend(_repetition_findings(segments, tokens, token_times, tier))
    findings.extend(_coverage_findings(segments, duration_seconds))

    word_count = len(tokens)
    if duration_seconds >= _LEXICAL_MIN_DURATION_SECONDS and word_count < _LEXICAL_MIN_WORDS:
        findings.append(
            (
                "fail",
                f"only {word_count} words transcribed for a {duration_seconds}s video "
                f"(below {_LEXICAL_MIN_WORDS})",
            )
        )

    status: QualityStatus = "pass"
    for severity, _message in findings:
        if severity == "fail":
            status = "fail"
        elif status == "pass":
            status = "warning"
    return QualityReport(status=status, warnings=[message for _severity, message in findings])
