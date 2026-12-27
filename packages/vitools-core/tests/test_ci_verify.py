"""Tests for scripts/ci_verify.py (loaded from the repo root via importlib).

The script is not an installed package, so the tests load it by path; the
subprocess seam is faked so nothing real runs.
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).parents[3]


def load_ci_verify() -> ModuleType:
    """Import scripts/ci_verify.py by path (it is not an installed package)."""
    spec = importlib.util.spec_from_file_location(
        "ci_verify", REPO_ROOT / "scripts" / "ci_verify.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ci_verify_detaches_stdin_and_bounds_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """The gate subprocess must not inherit stdin and must keep its timeout (Task 2b)."""
    module = load_ci_verify()
    calls: list[dict[str, Any]] = []

    def fake_run(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return subprocess.CompletedProcess(args=args[0], returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert module.main() == 0
    assert calls, "the gate command must have been invoked"
    assert calls[0].get("stdin") is subprocess.DEVNULL
    assert calls[0].get("timeout") == module.TIMEOUT_SECONDS


def test_ci_verify_maps_timeout_to_exit_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A gate timeout must exit 1 with a clean message, not a traceback (Task 2b)."""
    module = load_ci_verify()

    def fake_run(*args: Any, **kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd="uv", timeout=kwargs.get("timeout"))

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert module.main() == 1
    assert "timed out" in capsys.readouterr().err
