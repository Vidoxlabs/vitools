"""Tests for the crucible CLI (M1): version/help, doctor, stub exit codes.

Covers: --version/--help exit 0, usage error exit 2, the doctor healthy (0)
/ unhealthy (5) mapping with deterministic JSON envelopes on stdout, and
the milestone-gated stub subcommands failing cleanly with
CRUCIBLE_NOT_IMPLEMENTED (exit 3) on stderr — never a traceback. All tests
use tmp_path fake roots; nothing ever creates .crucible/ in a real checkout.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from crucible import __version__
from crucible.cli import STUB_SUBCOMMANDS, main


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    """--version prints 'crucible <version>' and exits 0."""
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert out.strip() == f"crucible {__version__}"


def test_help_flag_lists_subcommands(capsys: pytest.CaptureFixture[str]) -> None:
    """--help exits 0 and lists every subcommand."""
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    for name in ("doctor", *STUB_SUBCOMMANDS):
        assert name in out, name


def test_no_subcommand_exits_2_with_help_on_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    code = main([])
    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "usage" in captured.err.lower()


def test_stub_subcommands_fail_cleanly_with_exit_3(capsys: pytest.CaptureFixture[str]) -> None:
    """Every milestone-gated subcommand: exit 3, code on stderr, no traceback."""
    for name in STUB_SUBCOMMANDS:
        code = main([name])
        assert code == 3, name
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "CRUCIBLE_NOT_IMPLEMENTED" in captured.err
        assert "Traceback" not in captured.err


def test_doctor_json_healthy(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """doctor --json emits a deterministic JSON envelope on stdout, exit 0."""
    code = main(["doctor", "--root", str(tmp_path), "--json"])
    assert code == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["tool"] == "crucible"
    assert payload["version"] == __version__
    assert next(c["name"] for c in payload["checks"]) == "python_version"
    assert payload["root"] == str(tmp_path.resolve())
    # Deterministic envelope: sorted keys, stable across runs.
    again = main(["doctor", "--root", str(tmp_path), "--json"])
    assert again == 0
    assert json.loads(capsys.readouterr().out) == payload
    # The doctor never creates .crucible/ in the probed root.
    assert not (tmp_path / ".crucible").exists()


def test_doctor_human_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["doctor", "--root", str(tmp_path)])
    assert code == 0
    out = capsys.readouterr().out
    assert "crucible" in out
    assert "healthy: yes" in out


def test_doctor_unhealthy_exits_5(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An unresolvable root maps to CRUCIBLE_DOCTOR_FAILED (exit 5)."""
    missing = tmp_path / "missing"
    code = main(["doctor", "--root", str(missing), "--json"])
    assert code == 5
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["tool"] == "crucible"
    by_name = {c["name"]: c for c in payload["checks"]}
    assert by_name["session_root"]["ok"] is False


def test_doctor_honors_crucible_root_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    override = tmp_path / "override"
    override.mkdir()
    monkeypatch.setenv("CRUCIBLE_ROOT", str(override))
    monkeypatch.chdir(tmp_path)
    code = main(["doctor", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["root"] == str(override.resolve())
