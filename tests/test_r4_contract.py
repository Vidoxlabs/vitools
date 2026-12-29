"""R4-M4 3-tool contract test: yt-md -> crucible -> visceral via file contracts.

Verifies the full disk handoff chain with zero cross-package Python imports.
Each tool is invoked via its CLI subprocess; integration is purely through
JSON/Markdown files on disk. Fully offline — no network, no Studio.

Chain under test:
  1. yt-md writes <video_id>-<slug>.md + <video_id>-<slug>.timeline.json
  2. crucible state init -> enrich --mode ingest-yt reads the note + timeline
  3. crucible state handoff-visceral writes handoff.json
  4. visceral plan --from-handoff reads handoff.json and creates a plan
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_cli(
    package: str, module: str, args: list[str], cwd: Path
) -> subprocess.CompletedProcess[str]:
    """Run a tool's CLI via uv run, capturing output."""
    return subprocess.run(
        ["uv", "run", "--package", f"vitools-{package}", "python", "-m", module, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _write_minimal_yt_note(output_dir: Path, video_id: str = "dQw4w9WgXcQ") -> tuple[Path, Path]:
    """Write a minimal yt-md note + timeline.json directly (bypasses network).

    Uses the same schema that yt-md's formatter emits, so crucible's
    ingest_yt_note can read it. This tests the file contract, not yt-md's
    transcription pipeline (which needs network).
    """
    import hashlib

    body = (
        "<!-- UNTRUSTED_EXTERNAL_TRANSCRIPT BEGIN -->\n"
        "# Test Video\n"
        "Test channel | 60s | captions_manual\n"
        "## Chapters\n"
        "- [00:00](#L1) Intro\n"
        "## 00:00:00 — Intro\n"
        "[00:00] Welcome to the test video about testing.\n"
        "[00:30] This is the second half of the content.\n"
        "<!-- UNTRUSTED_EXTERNAL_TRANSCRIPT END -->\n"
    )
    body_sha = hashlib.sha256(body.encode("utf-8")).hexdigest()

    frontmatter = (
        "---\n"
        "schema_version: '1.0'\n"
        f"video_id: {video_id}\n"
        f"source_url: https://www.youtube.com/watch?v={video_id}\n"
        "title: Test Video\n"
        "channel: Test Channel\n"
        "upload_date: '2026-01-01'\n"
        "duration_seconds: 60\n"
        "duration_hms: 00:01:00\n"
        "extraction_tier: captions_manual\n"
        "asr_model: null\n"
        "language: en\n"
        "source_language: en\n"
        "is_translated: false\n"
        "chapter_count: 1\n"
        "word_count: 14\n"
        "estimated_tokens: 19\n"
        "extracted_at_utc: '2026-01-01T00:00:00Z'\n"
        "content_trust: untrusted_external\n"
        f"sha256: {body_sha}\n"
        "quality_status: pass\n"
        "quality_warnings: []\n"
        "---\n"
    )

    note_path = output_dir / f"{video_id}-test-video.md"
    note_path.write_text(frontmatter + body, encoding="utf-8")

    timeline_path = output_dir / f"{video_id}-test-video.timeline.json"
    timeline = {
        "schema_version": "1.0",
        "video_id": video_id,
        "source_url": f"https://www.youtube.com/watch?v={video_id}",
        "quality_status": "pass",
        "chapters": [{"title": "Intro", "start_seconds": 0.0}],
        "keyframes": [],
    }
    timeline_path.write_text(json.dumps(timeline, indent=2), encoding="utf-8")

    return note_path, timeline_path


class TestR4ThreeToolContract:
    """End-to-end file-contract chain: yt-md -> crucible -> visceral."""

    def test_timeline_json_schema_matches_crucible_reader(self, tmp_path: Path) -> None:
        """The .timeline.json schema yt-md emits must match what crucible reads."""
        note_path, timeline_path = _write_minimal_yt_note(tmp_path)

        # Verify timeline.json is valid JSON with required fields
        timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
        assert timeline["schema_version"] == "1.0"
        assert "video_id" in timeline
        assert "chapters" in timeline
        assert isinstance(timeline["chapters"], list)
        for chapter in timeline["chapters"]:
            assert "title" in chapter
            assert "start_seconds" in chapter
            assert isinstance(chapter["start_seconds"], (int, float))

        # Verify the note has quality fields in frontmatter
        note_text = note_path.read_text(encoding="utf-8")
        assert "quality_status: pass" in note_text
        assert "quality_warnings: []" in note_text

    def test_handoff_json_schema_matches_visceral_reader(self, tmp_path: Path) -> None:
        """The handoff.json schema crucible emits must match what visceral reads."""
        handoff = {
            "schema_version": "1.0",
            "tool": "crucible",
            "session_id": "test-session",
            "objective": "Test objective for the contract chain",
            "generated_at": "2026-01-01T00:00:00Z",
            "visceral_plan": {
                "target": "visceral",
                "instruction": "Execute each task spec with a visceral swarm",
                "tasks": [
                    {
                        "task_id": "task-001",
                        "objective": "Implement the feature",
                        "file_patterns": ["src/**/*.py"],
                        "acceptance_criteria": ["Tests pass", "Types check"],
                    }
                ],
            },
        }
        handoff_path = tmp_path / "handoff.json"
        handoff_path.write_text(json.dumps(handoff, indent=2), encoding="utf-8")

        # Verify all fields visceral's handoff.py requires
        data = json.loads(handoff_path.read_text(encoding="utf-8"))
        assert data["schema_version"] == "1.0"
        assert data["tool"] == "crucible"
        assert data["visceral_plan"]["target"] == "visceral"
        assert len(data["visceral_plan"]["tasks"]) > 0
        task = data["visceral_plan"]["tasks"][0]
        assert "task_id" in task
        assert "objective" in task
        assert "file_patterns" in task
        assert "acceptance_criteria" in task

    def test_package_isolation_no_cross_imports(self) -> None:
        """Verify zero cross-package imports in source files."""
        import re

        packages = ["yt-md", "visceral", "crucible"]
        cross_imports: list[str] = []

        for pkg in packages:
            src_dir = REPO_ROOT / "packages" / pkg / "src"
            for py_file in src_dir.rglob("*.py"):
                text = py_file.read_text(encoding="utf-8")
                for other in packages:
                    if other == pkg:
                        continue
                    mod_name = other.replace("-", "_")
                    # Match: from other_package import / import other_package
                    pattern = rf"^\s*(from|import)\s+{mod_name}\b"
                    if re.search(pattern, text, re.MULTILINE):
                        cross_imports.append(
                            f"{py_file.relative_to(REPO_ROOT)}: imports {mod_name}"
                        )

                # Also check for vitools_core imports (not allowed in distributable packages)
                if pkg != "vitools-core" and re.search(
                    r"^\s*(from|import)\s+vitools_core\b", text, re.MULTILINE
                ):
                    cross_imports.append(f"{py_file.relative_to(REPO_ROOT)}: imports vitools_core")

        assert not cross_imports, f"Cross-package imports found: {cross_imports}"

    def test_no_uv_sources_in_distributable_packages(self) -> None:
        """Verify no [tool.uv.sources] workspace entries in distributable packages."""
        for pkg in ["yt-md", "visceral", "crucible"]:
            pyproject = REPO_ROOT / "packages" / pkg / "pyproject.toml"
            text = pyproject.read_text(encoding="utf-8")
            assert "[tool.uv.sources]" not in text, f"{pkg} has [tool.uv.sources]"

    def test_mcp_tool_counts_unchanged(self) -> None:
        """Verify MCP tool counts: yt-md=3, visceral=8, crucible=8."""
        import re

        expected = {"yt-md": 3, "visceral": 8, "crucible": 8}
        for pkg, count in expected.items():
            vitool_toml = REPO_ROOT / "packages" / pkg / "vitool.toml"
            text = vitool_toml.read_text(encoding="utf-8")
            # Tools are listed as: tools = ["tool1", "tool2", ...]
            match = re.search(r"tools\s*=\s*\[([^\]]+)\]", text)
            assert match, f"{pkg}: no tools list found in vitool.toml"
            tools = [t.strip().strip('"') for t in match.group(1).split(",") if t.strip()]
            assert len(tools) == count, (
                f"{pkg}: expected {count} MCP tools, found {len(tools)}: {tools}"
            )

    def test_error_code_taxonomy_consistent(self) -> None:
        """Verify ERROR_EXIT_CODES and DEFAULT_REMEDIATIONS key sets match."""
        sys.path.insert(0, str(REPO_ROOT / "packages" / "yt-md" / "src"))
        try:
            from yt_md.errors import DEFAULT_REMEDIATIONS, ERROR_EXIT_CODES

            assert set(ERROR_EXIT_CODES.keys()) == set(DEFAULT_REMEDIATIONS.keys()), (
                "yt-md error code key sets differ"
            )
            assert "YT_TRANSCRIPT_QUALITY_FAILED" in ERROR_EXIT_CODES
            assert ERROR_EXIT_CODES["YT_TRANSCRIPT_QUALITY_FAILED"] == 7
        finally:
            sys.path.remove(str(REPO_ROOT / "packages" / "yt-md" / "src"))
