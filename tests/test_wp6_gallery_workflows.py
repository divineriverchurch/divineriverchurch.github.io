#!/usr/bin/env python3
from __future__ import annotations

import re
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_DIR = PROJECT_ROOT / ".github" / "workflows"
ENV_EXAMPLE = PROJECT_ROOT / "admin_worker" / ".env.example"
EMAIL_PATTERN = re.compile(
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
)

GALLERY_WORKFLOWS = (
    WORKFLOW_DIR / "gallery-backup-verify.yml",
    WORKFLOW_DIR / "gallery-cleanup-plan.yml",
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


@pytest.mark.parametrize("workflow_path", GALLERY_WORKFLOWS)
def test_WP6_gallery_workflow_is_dispatch_only_read_only_and_safe(workflow_path):
    yaml = pytest.importorskip("yaml")
    text = workflow_path.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)

    triggers = workflow.get("on", workflow.get(True))
    assert set(triggers) == {"workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read"}

    assert "actions/checkout@v6" in text
    assert "actions/setup-python@v5" in text
    assert "actions/upload-artifact@v4" in text
    assert "python3 - <<" in text

    for forbidden in (
        "rm -rf",
        "delete-object",
        "delete_object",
        "aws s3 rm",
        "shutil.rmtree",
        "--publish",
        "git commit",
        "git push",
        "ghp_",
        "github_pat_",
        "BEGIN PRIVATE KEY",
        "sk-",
    ):
        assert forbidden not in text, forbidden


def test_WP6_gallery_workflow_inputs_and_guard_notices():
    yaml = pytest.importorskip("yaml")
    backup_text = (
        WORKFLOW_DIR / "gallery-backup-verify.yml"
    ).read_text(encoding="utf-8")
    cleanup_text = (
        WORKFLOW_DIR / "gallery-cleanup-plan.yml"
    ).read_text(encoding="utf-8")

    backup = yaml.safe_load(backup_text)
    cleanup = yaml.safe_load(cleanup_text)
    backup_inputs = backup["jobs"][next(iter(backup["jobs"]))]["steps"]
    assert "manifest_path" in str(backup_inputs)

    cleanup_triggers = cleanup.get("on", cleanup.get(True))
    cleanup_inputs = cleanup_triggers["workflow_dispatch"]["inputs"]
    assert cleanup_inputs["approval_ticket"]["required"] is True
    assert "DEC-03" in cleanup_text
    assert "independent second approval" in cleanup_text
    assert "DEC-03" in backup_text


def test_WP6_env_example_covers_all_admin_worker_env_names():
    entries = _env_example_entries()

    discovered: set[str] = set()
    for path in sorted((PROJECT_ROOT / "admin_worker").glob("*.py")):
        source = path.read_text(encoding="utf-8")
        discovered.update(
            name
            for name in re.findall(r'"([A-Z][A-Z0-9_]{2,})"', source)
            if name.startswith(("ADMIN_", "CF_", "GITHUB_"))
            or name in {"ENV", "APP_ENV"}
        )

    assert set(entries) == discovered

    for key, value in entries.items():
        assert value == "" or (
            value.startswith("<") and value.endswith(">")
        ), f"{key} is not a placeholder"
        assert not EMAIL_PATTERN.search(value)
        assert "http://" not in value and "https://" not in value
