"""CI-enforced authoring rules for the four canonical Crucible skills."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from crucible.corpus import count_tokens

REPO_ROOT = Path(__file__).resolve().parents[3]
SKILL_NAMES = ("crucible", "crucible-orchestrator", "crucible-worker", "crucible-trial")
SECOND_PERSON_RE = re.compile(r"\b(you|your|yours|yourself|yourselves)\b", re.IGNORECASE)
TRIGGER_RE = re.compile(r'"([^"\n]+)"')
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def _skill_file(name: str) -> Path:
    return REPO_ROOT / "skills" / name / "SKILL.md"


def _split_document(path: Path) -> tuple[dict[str, Any], str, str]:
    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines(keepends=True)
    assert lines and lines[0].strip() == "---", f"{path}: frontmatter must open on line 1"
    closing = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    assert closing is not None, f"{path}: frontmatter must close"
    frontmatter = yaml.safe_load("".join(lines[1:closing]))
    assert isinstance(frontmatter, dict), f"{path}: frontmatter must be a mapping"
    return frontmatter, "".join(lines[closing + 1 :]), raw


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_skill_frontmatter_and_description_contract(name: str) -> None:
    path = _skill_file(name)
    frontmatter, body, raw = _split_document(path)
    assert frontmatter.get("name") == name
    assert NAME_RE.fullmatch(name) is not None
    assert "version" not in frontmatter
    description = frontmatter.get("description")
    assert isinstance(description, str) and 1 <= len(description) <= 1024
    triggers = [phrase.strip() for phrase in TRIGGER_RE.findall(description) if phrase.strip()]
    assert len(triggers) >= 4, f"{name}: description needs four concrete trigger phrases"
    assert "Use when" in description and "Do not use when" in description
    assert "Use when" in body and "Do not use when" in body
    assert len(body.splitlines()) <= 500
    assert len(raw.encode("utf-8")) <= 24_000


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_skill_body_token_budget(name: str) -> None:
    _frontmatter, body, _raw = _split_document(_skill_file(name))
    tokens = count_tokens(body)
    assert 750 <= tokens <= 1100, f"{name}: body has {tokens} M2 tokens, expected 750..1100"


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_no_second_person_anywhere_in_skill_bundle(name: str) -> None:
    directory = REPO_ROOT / "skills" / name
    files = [path for path in directory.rglob("*") if path.is_file()]
    assert files
    for path in files:
        raw = path.read_bytes()
        assert len(raw) < 200_000, f"{path}: bundled file exceeds site/export.toml max_file_bytes"
        text = raw.decode("utf-8")
        matches = SECOND_PERSON_RE.findall(text)
        assert not matches, f"{path}: second-person pronouns found: {matches[:5]}"


def test_required_reference_and_agent_files_exist() -> None:
    required = {
        "crucible-orchestrator": "references/delegation-schema.md",
        "crucible-worker": "references/authority-tiers.md",
        "crucible-trial": "references/papercoder-bfts-spec.md",
    }
    for name, relative in required.items():
        assert (_skill_file(name).parent / relative).is_file(), f"{name}: missing {relative}"
    for name in SKILL_NAMES:
        agent = _skill_file(name).parent / "agents" / "openai.yaml"
        assert agent.is_file(), f"{name}: missing agents/openai.yaml"
        payload = yaml.safe_load(agent.read_text(encoding="utf-8"))
        assert isinstance(payload, dict) and isinstance(payload.get("interface"), dict)
        interface = payload["interface"]
        for key in ("display_name", "short_description", "default_prompt"):
            assert isinstance(interface.get(key), str) and interface[key].strip()
