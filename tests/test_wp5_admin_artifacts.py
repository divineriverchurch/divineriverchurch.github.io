#!/usr/bin/env python3
from __future__ import annotations

import re
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_EXAMPLE = PROJECT_ROOT / "admin_worker" / ".env.example"
AUTH_SOURCE = PROJECT_ROOT / "admin_worker" / "auth.py"
CI_WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "ci.yml"
EMAIL_PATTERN = re.compile(
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
)


def _env_example_entries() -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, separator, value = stripped.partition("=")
        assert separator, stripped
        entries[key] = value
    return entries


def test_WP5_env_example_matches_admin_env_names_with_placeholders():
    source_names = set(
        re.findall(r'"([A-Z][A-Z0-9_]{2,})"', AUTH_SOURCE.read_text(encoding="utf-8"))
    )
    required_names = {
        name
        for name in source_names
        if name.startswith(("ADMIN_", "CF_", "GITHUB_"))
        or name in {"ENV", "APP_ENV"}
    }

    entries = _env_example_entries()
    assert set(entries) == required_names

    for key, value in entries.items():
        assert value == "" or (
            value.startswith("<") and value.endswith(">")
        ), f"{key} contains a non-placeholder value"
        assert not EMAIL_PATTERN.search(value), f"{key} contains an email"
        assert "http://" not in value and "https://" not in value

    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    assert "DEC-03" in text
    assert not EMAIL_PATTERN.search(text)


def test_WP5_gitignore_keeps_env_example_tracked():
    lines = {
        line.strip()
        for line in (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    }
    assert ".env" in lines
    assert ".env.*" in lines
    assert "!.env.example" in lines


def test_WP5_ci_workflow_is_read_only_and_secret_free():
    yaml = pytest.importorskip("yaml")
    text = CI_WORKFLOW.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)

    triggers = workflow.get("on", workflow.get(True))
    assert "pull_request" in triggers
    assert triggers["push"]["branches"] == ["main", "joels-branch"]
    assert workflow["permissions"] == {"contents": "read"}

    assert "python3 -m compileall -q build.py scripts admin_worker" in text
    assert "python3 -m pytest -q" in text
    assert "SITE_BASE_URL: https://divineriverchurch.org" in text
    assert "node --check src/assets/js/main.js" in text
    assert "yaml.safe_load" in text

    assert "--publish" not in text
    assert "secrets." not in text
    for marker in ("ghp_", "github_pat_", "BEGIN PRIVATE KEY", "sk-"):
        assert marker not in text

    for path in sorted((PROJECT_ROOT / ".github" / "workflows").glob("*.yml")):
        with path.open(encoding="utf-8") as handle:
            assert yaml.safe_load(handle) is not None
