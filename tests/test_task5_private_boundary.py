#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build
from admin_worker.github_app import _public_payload, public_payload_sha256


def test_task5_public_payload_allow_list_excludes_private_fields():
    draft = {
        "id": "opaque-request-id",
        "event_id": "event-1",
        "title": "Public title",
        "created_by": "editor.test@example.invalid",
        "approved_by": "approver.test@example.invalid",
        "source_revision": "secret-revision",
        "details": {
            "summary": "Public summary",
            "private_notes": "PRIVATE_NOTE_APPROVAL_7Q",
            "contact": "staff@example.invalid",
        },
    }
    payload = _public_payload(draft)
    assert payload["event_id"] == "event-1"
    assert payload["details"]["summary"] == "Public summary"
    assert "created_by" not in payload
    assert "approved_by" not in payload
    assert "source_revision" not in payload
    assert "PRIVATE_NOTE_APPROVAL_7Q" not in str(payload)
    assert "@example.invalid" not in str(payload)
    assert public_payload_sha256(draft) == public_payload_sha256(dict(draft))


def test_task5_build_rejects_private_artifacts(tmp_path):
    private = tmp_path / "admin_data"
    private.mkdir()
    (private / "admin.sqlite3").write_bytes(b"not-public")
    with pytest.raises(build.BuildValidationError):
        build.validate_no_private_artifacts(tmp_path, "src/")
