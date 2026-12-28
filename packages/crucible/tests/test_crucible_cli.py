"""Tests for the crucible CLI: version/help, doctor, and the M5 surface.

The M1 stub-era assertions are replaced by real-surface checks: former stub
Groups expose help without the retired error, while the M5 CLI tests exercise
argv -> exit code + JSON envelope for every command family.  All state uses
tmp_path fake roots; nothing creates .crucible/ in a real checkout.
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
    """--help exits 0 and lists every top-level command group."""
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    for name in (
        "doctor",
        "state",
        "search",
        "fetch",
        "enrich",
        "corpus",
        "claim",
        "trial",
        "eval",
    ):
        assert name in out, name


def test_no_subcommand_exits_2_with_help_on_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    code = main([])
    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "usage" in captured.err.lower()


def test_former_stub_subcommands_now_expose_real_help(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Retired stubs are real groups; none emits CRUCIBLE_NOT_IMPLEMENTED."""
    for name in STUB_SUBCOMMANDS:
        with pytest.raises(SystemExit) as excinfo:
            main([name, "--help"])
        assert excinfo.value.code == 0, name
        captured = capsys.readouterr()
        assert "CRUCIBLE_NOT_IMPLEMENTED" not in captured.err
        assert "Traceback" not in captured.err


def test_doctor_json_healthy(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """doctor emits a deterministic JSON envelope on stdout, exit 0."""
    code = main(["doctor", "--root", str(tmp_path), "--json"])
    assert code == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["tool"] == "crucible"
    assert payload["version"] == __version__
    result = payload["result"]
    assert next(c["name"] for c in result["checks"]) == "python_version"
    assert result["root"] == str(tmp_path.resolve())
    # The default is the same deterministic JSON envelope as explicit --json.
    again = main(["doctor", "--root", str(tmp_path)])
    assert again == 0
    assert json.loads(capsys.readouterr().out) == payload
    # The doctor never creates .crucible/ in the probed root.
    assert not (tmp_path / ".crucible").exists()


def test_doctor_human_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["doctor", "--root", str(tmp_path), "--format", "markdown"])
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
    assert payload["ok"] is False
    by_name = {c["name"]: c for c in payload["result"]["checks"]}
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
    assert payload["result"]["root"] == str(override.resolve())
