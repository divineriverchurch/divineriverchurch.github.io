#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scripts.import_annual_planner as importer

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_EVENTS = PROJECT_ROOT / "src" / "data" / "events.json"


def _production_digest() -> str:
    return hashlib.sha256(PRODUCTION_EVENTS.read_bytes()).hexdigest()


def _run(monkeypatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["import_annual_planner.py", *args])
    return importer.main()


def test_publish_rejected_without_approval_ref_or_confirmation(
    monkeypatch, tmp_path, capsys
):
    before = _production_digest()
    output = tmp_path / "events.json"

    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(importer.CSV_PATH),
        "--output",
        str(output),
    )

    assert rc == 2
    assert not output.exists()
    assert _production_digest() == before
    assert "approval-ref" in capsys.readouterr().err


def test_publish_rejected_for_blank_or_fixture_bypass_approval(
    monkeypatch, tmp_path
):
    before = _production_digest()
    output = tmp_path / "events.json"

    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(importer.CSV_PATH),
        "--output",
        str(output),
        "--approval-ref",
        "   ",
        "--confirm-approved",
    )
    assert rc == 2
    assert not output.exists()

    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(importer.CSV_PATH),
        "--output",
        str(output),
        "--approval-ref",
        "fixture",
        "--confirm-approved",
    )
    assert rc == 2
    assert not output.exists()
    assert _production_digest() == before


def test_publish_rejected_when_conflicts_exist(monkeypatch, tmp_path):
    before = _production_digest()
    conflict_csv = tmp_path / "conflicts.csv"
    conflict_csv.write_text(
        "date,end_date,activity\n"
        "2026-01-01,2026-01-01,Worship Service\n"
        "2026-01-01,2026-01-01,Worship Service\n",
        encoding="utf-8",
    )
    output = tmp_path / "events.json"

    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(conflict_csv),
        "--output",
        str(output),
        "--approval-ref",
        "OWNER-APPROVED-42",
        "--confirm-approved",
    )

    assert rc == 2
    assert not output.exists()
    assert _production_digest() == before


def test_fixture_publish_to_production_is_rejected(monkeypatch):
    before = _production_digest()

    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(importer.CSV_PATH),
        "--output",
        str(PRODUCTION_EVENTS),
        "--approval-ref",
        "OWNER-APPROVED-42",
        "--confirm-approved",
    )

    assert rc == 2
    assert _production_digest() == before


def test_fixture_publish_to_explicit_test_target_is_allowed(
    monkeypatch, tmp_path
):
    before = _production_digest()
    output = tmp_path / "fixture-events.json"

    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(importer.CSV_PATH),
        "--output",
        str(output),
        "--approval-ref",
        "OWNER-APPROVED-42",
        "--confirm-approved",
    )

    assert rc == 0
    assert output.exists()
    assert len(json.loads(output.read_text(encoding="utf-8"))["events"]) == 145
    assert _production_digest() == before


def test_dry_run_produces_provenance_and_conflict_summary(
    monkeypatch, tmp_path
):
    before = _production_digest()
    staging = tmp_path / "staging"
    monkeypatch.setattr(importer, "STAGING_DIR", staging)

    rc = _run(monkeypatch, "--dry-run", "--input", str(importer.CSV_PATH))

    assert rc == 0
    report = json.loads(
        (staging / "import_report.json").read_text(encoding="utf-8")
    )
    assert report["total_rows"] == 145
    assert len(report["valid"]) == 145
    assert report["source_sha256"]
    assert report["source_hashes_count"] == 145
    assert "collisions" in report
    assert _production_digest() == before


def test_annual_planner_dry_run_workflow_is_valid_yaml():
    yaml = pytest.importorskip("yaml")

    workflow_path = (
        PROJECT_ROOT
        / ".github"
        / "workflows"
        / "annual-planner-dry-run.yml"
    )
    text = workflow_path.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)

    triggers = workflow.get("on", workflow.get(True))
    assert list(triggers) == ["workflow_dispatch"]
    assert workflow["permissions"] == {"contents": "read"}
    assert "--publish" not in text
