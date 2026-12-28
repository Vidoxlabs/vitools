"""Tests for visceral.leases.patterns_overlap segment-aware glob semantics.

``*`` matches within one path segment, ``**`` matches across directories.
Comparison folds segments with NFKC+casefold (mirroring blocked-folder
folding) so case-insensitive filesystems cannot alias two disjoint-looking
leases onto the same tree: the check is conservative — it may report
overlap for patterns that are disjoint on a case-sensitive filesystem,
never the reverse.
"""

from __future__ import annotations

import pytest

from visceral.leases import patterns_overlap


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        # Identical patterns always overlap.
        ("src/auth/**", "src/auth/**", True),
        ("plans/*.md", "plans/*.md", True),
        # Disjoint literal trees do not overlap.
        ("src/mod0/**", "src/mod1/**", False),
        ("src/mod0/**", "src/mod2/**", False),
        ("a/b/c", "a/b/d", False),
        # '*' stays within one segment; '**' crosses directories.
        ("src/*", "src/**", True),  # src/x matched by both
        ("src/*", "src/auth/*", False),  # different depths
        ("src/**", "src/auth/*", True),  # src/auth/x matched by both
        ("src/**", "src", True),  # ** matches zero segments
        ("src", "src", True),
        ("src", "src/auth", False),
        ("**", "src/auth/**", True),
        ("**", "**", True),
        ("**", "anything/at/all", True),
        # Segment-level glob intersection.
        ("plans/*.md", "plans/*.txt", False),  # no string ends with both
        ("src/a*", "src/*b", True),  # "ab" matches both
        ("src/auth/*.py", "src/*/test_*.py", True),  # src/auth/test_x.py
        ("src/auth/*.py", "src/*/test_*.txt", False),
        ("src/*.py", "src/auth/*.py", False),  # depth differs
        # Conservative NFKC+casefold folding: case variants overlap.
        ("SRC/auth/**", "src/auth/**", True),
        ("Src/MOD0/**", "src/mod0/**", True),
        # Degenerate inputs never crash (validated upstream).
        ("", "src", False),
    ],
)
def test_patterns_overlap(a: str, b: str, expected: bool) -> None:
    """Segment-aware overlap semantics, including symmetry."""
    assert patterns_overlap(a, b) is expected
    assert patterns_overlap(b, a) is expected
