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
LIVE_EVENTS = PROJECT_ROOT / "src" / "data" / "events.json"
POSTER = "assets/images/events/2026-10-19 20.36.21.jpeg"


def _event(activity: str, date_value: str, end_date: str | None = None, **extra):
    event = {
        "activity": activity,
        "title": activity,
        "date": date_value,
        "end_date": end_date or date_value,
        "media": {
            "poster": POSTER,
            "poster_alt": f"{activity} poster",
            "gallery": [],
        },
    }
    event.update(extra)
    return event


def _write_planner(
    path: Path,
    events: list[dict],
    *,
    year: int = 2027,
    coverage: dict | None = None,
) -> Path:
    payload = {
        "year": year,
        "count": len(events),
        "events": events,
    }
    if coverage is not None:
        payload["coverage"] = coverage
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _run(monkeypatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["import_annual_planner.py", *args])
    return importer.main()


def _target_events(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["events"]


def _publish(monkeypatch, source: Path, target: Path, approval: str = "OWNER-C1") -> int:
    return _run(
        monkeypatch,
        "--publish",
        "--input",
        str(source),
        "--output",
        str(target),
        "--approval-ref",
        approval,
        "--confirm-approved",
    )


def test_c1_coverage_metadata_flags_conflicts_and_window_validation(tmp_path):
    coverage = {
        "scope": "partial",
        "start": "2027-01-01",
        "end": "2027-02-28",
    }
    source = _write_planner(
        tmp_path / "window.json",
        [
            _event("January Prayer", "2027-01-31", "2027-02-02"),
            _event("Outside Window", "2027-03-01"),
        ],
        coverage=coverage,
    )
    result = importer.import_from_source(source)
    assert result["coverage"]["scope"] == "partial"
    assert result["coverage"]["covered_months"] == ["2027-01", "2027-02"]
    assert result["coverage"]["confirmed"] is True
    assert result["coverage"]["original_filename"] == "window.json"
    assert result["coverage"]["source_checksum"] == result["source_sha256"]
    assert result["coverage"]["actual_row_count"] == 2
    assert [row["activity"] for row in result["valid"]] == ["January Prayer"]
    assert result["coverage_mismatches"][0]["row"] == 2
    assert result["coverage_mismatches"][0]["reason"] == "start date outside confirmed coverage"

    cli = importer.import_from_source(
        _write_planner(
            tmp_path / "cross-year.json",
            [_event("Watchnight", "2027-12-31", "2028-01-02")],
            coverage={"scope": "partial", "start": "2027-12-01", "end": "2027-12-31"},
        )
    )
    assert len(cli["valid"]) == 1
    assert cli["valid"][0]["end_date"] == "2028-01-02"

    months_only = importer.import_from_source(
        _write_planner(
            tmp_path / "months.json",
            [_event("January Prayer", "2027-01-10")],
            coverage={"scope": "partial", "months": ["2027-01", "2027-02"]},
        )
    )
    assert months_only["coverage"]["start"] == "2027-01-01"
    assert months_only["coverage"]["end"] == "2027-02-28"
    assert not months_only["coverage_mismatches"]

    with pytest.raises(importer.PlannerImportError, match="Conflicting coverage metadata"):
        importer.import_from_source(
            source,
            coverage={"scope": "partial", "start": "2027-02-01", "end": "2027-02-28"},
        )
    with pytest.raises(importer.PlannerImportError, match="Full coverage must cover"):
        importer.import_from_source(
            _write_planner(
                tmp_path / "bad-full.json",
                [_event("January Prayer", "2027-01-10")],
                coverage={"scope": "full", "start": "2027-01-01", "end": "2027-01-31"},
            )
        )
    with pytest.raises(importer.PlannerImportError, match="Coverage requires start and end"):
        importer.import_from_source(
            _write_planner(
                tmp_path / "bad-partial.json",
                [_event("January Prayer", "2027-01-10")],
                coverage={"scope": "partial"},
            )
        )


def test_c1_dry_run_stages_proposed_merge_without_writing_live_or_approving(
    monkeypatch, tmp_path
):
    live_before = hashlib.sha256(LIVE_EVENTS.read_bytes()).hexdigest()
    source = _write_planner(
        tmp_path / "events_2027.json",
        [
            _event("January Prayer", "2027-01-10"),
            _event("February Prayer", "2027-02-10"),
        ],
        coverage={"scope": "partial", "start": "2027-01-01", "end": "2027-02-28"},
    )
    report_path = tmp_path / "report.json"
    staged_path = tmp_path / "staged.json"
    rc = _run(
        monkeypatch,
        "--dry-run",
        "--input",
        str(source),
        "--report-output",
        str(report_path),
        "--staged-output",
        str(staged_path),
    )
    assert rc == 0
    assert hashlib.sha256(LIVE_EVENTS.read_bytes()).hexdigest() == live_before
    report = json.loads(report_path.read_text(encoding="utf-8"))
    staged = json.loads(staged_path.read_text(encoding="utf-8"))
    assert report["coverage_scope"] == "partial"
    assert report["coverage_confirmed"] is True
    assert report["coverage"]["covered_months"] == ["2027-01", "2027-02"]
    assert report["reconciliation"]["counts"]["new"] == 2
    assert report["reconciliation"]["unresolved_conflicts"] == 0
    assert staged["coverage"]["source_checksum"] == report["source_sha256"]
    assert staged["source_sha256"] == report["source_sha256"]
    assert staged["canonical_revision"] == report["canonical_revision"]
    existing_ids = {event["id"] for event in _target_events(LIVE_EVENTS)}
    staged_new = [event for event in staged["events"] if event["id"] not in existing_ids]
    assert len(staged_new) == 2
    assert all(event["published"] is False for event in staged_new)
    assert all(event["review_status"] == "draft" for event in staged_new)
    assert existing_ids <= {event["id"] for event in staged["events"]}


def test_c1_january_then_february_additive_imports_and_identical_retry(
    monkeypatch, tmp_path
):
    target = tmp_path / "events.json"
    january = _write_planner(
        tmp_path / "january.json",
        [_event("January Prayer", "2027-01-10")],
        coverage={"scope": "partial", "start": "2027-01-01", "end": "2027-01-31"},
    )
    february = _write_planner(
        tmp_path / "february.json",
        [_event("February Prayer", "2027-02-10")],
        coverage={"scope": "partial", "start": "2027-02-01", "end": "2027-02-28"},
    )
    assert _publish(monkeypatch, january, target, "OWNER-JAN") == 0
    january_events = _target_events(target)
    assert len(january_events) == 1
    assert _publish(monkeypatch, february, target, "OWNER-FEB") == 0
    february_events = _target_events(target)
    assert len(february_events) == 2
    assert february_events[0] == january_events[0]
    assert [event["activity"] for event in february_events] == [
        "January Prayer",
        "February Prayer",
    ]
    before_retry = target.read_bytes()
    assert _publish(monkeypatch, february, target, "OWNER-FEB-RETRY") == 0
    assert target.read_bytes() == before_retry
    assert len(_target_events(target)) == 2


def test_c1_changed_source_checksum_skips_unchanged_and_adds_new(
    monkeypatch, tmp_path
):
    target = tmp_path / "events.json"
    first = _write_planner(
        tmp_path / "batch-ab.json",
        [
            _event("Event A", "2027-03-01"),
            _event("Event B", "2027-04-01"),
        ],
        coverage={"scope": "partial", "start": "2027-01-01", "end": "2027-06-30"},
    )
    assert _publish(monkeypatch, first, target, "OWNER-AB") == 0
    published_ab = _target_events(target)
    second = _write_planner(
        tmp_path / "batch-abc.json",
        [
            _event("Event A", "2027-03-01"),
            _event("Event B", "2027-04-01"),
            _event("Event C", "2027-05-01"),
        ],
        coverage={"scope": "partial", "start": "2027-01-01", "end": "2027-06-30"},
    )
    preview = importer.import_from_source(second, existing_path=target)
    assert preview["reconciliation"]["counts"] == {
        "new": 1,
        "unchanged": 2,
        "conflict": 0,
    }
    assert preview["source_sha256"] != importer.sha256_hash(
        (tmp_path / "batch-ab.json").read_bytes()
    )
    assert _publish(monkeypatch, second, target, "OWNER-ABC") == 0
    published_abc = _target_events(target)
    assert len(published_abc) == 3
    assert published_abc[:2] == published_ab
    assert published_abc[2]["activity"] == "Event C"
    assert published_abc[2]["approval_ref"] == "OWNER-ABC"


def test_c1_manual_duplicate_requires_review_and_link_preserves_existing_id(
    monkeypatch, tmp_path
):
    target = tmp_path / "events.json"
    manual = _event("Youth Conference", "2027-06-01")
    manual.update(
        {
            "id": "manual-youth-conference",
            "published": True,
            "editorial": "approved",
            "admin_state": "scheduled",
            "approval_ref": "OWNER-MANUAL",
            "use_site_youtube": False,
            "use_site_facebook": False,
            "use_site_directions": False,
        }
    )
    target.write_text(json.dumps({"events": [manual]}), encoding="utf-8")
    original_bytes = target.read_bytes()
    source = _write_planner(
        tmp_path / "youth.json",
        [_event("Youth Conference", "2027-06-01", venue="Main Hall")],
        coverage={"scope": "partial", "start": "2027-01-01", "end": "2027-12-31"},
    )
    preview = importer.import_from_source(source, existing_path=target)
    row = preview["reconciliation"]["rows"][0]
    assert row["classification"] == "conflict"
    assert row["resolved"] is False
    assert row["reasons"] == ["possible_duplicate_under_different_id"]
    assert row["candidate_ids"] == ["manual-youth-conference"]
    assert target.read_bytes() == original_bytes
    incoming_id = preview["valid"][0]["id"]

    assert _publish(monkeypatch, source, target, "OWNER-C1") == 2
    assert target.read_bytes() == original_bytes

    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(source),
        "--output",
        str(target),
        "--approval-ref",
        "OWNER-C1",
        "--confirm-approved",
        "--link-existing",
        f"{incoming_id}=manual-youth-conference",
    )
    assert rc == 0
    events = _target_events(target)
    assert [event["id"] for event in events] == ["manual-youth-conference"]
    assert events[0]["approval_ref"] == "OWNER-MANUAL"
    assert target.read_bytes() == original_bytes


def test_c1_changed_date_requires_link_and_approval_and_preserves_enrichment(
    monkeypatch, tmp_path
):
    target = tmp_path / "events.json"
    existing = _event("Youth Conference", "2027-06-01")
    existing.update(
        {
            "id": "existing-youth",
            "venue": "Main Hall",
            "summary": "Owner summary",
            "published": True,
            "editorial": "approved",
            "admin_state": "scheduled",
            "approval_ref": "OWNER-OLD",
            "approved_at": "2026-12-01T00:00:00Z",
            "use_site_youtube": True,
            "use_site_facebook": False,
            "use_site_directions": False,
            "external_links": {"tiktok": {"label": "TikTok", "url": "https://example.test"}},
        }
    )
    existing["media"]["gallery"] = [{"image": POSTER, "alt": "Owner gallery"}]
    target.write_text(json.dumps({"events": [existing]}), encoding="utf-8")
    source = _write_planner(
        tmp_path / "changed-date.json",
        [_event("Youth Conference", "2027-06-02", venue="Main Hall")],
        coverage={"scope": "partial", "start": "2027-01-01", "end": "2027-12-31"},
    )
    preview = importer.import_from_source(source, existing_path=target)
    row = preview["reconciliation"]["rows"][0]
    assert row["classification"] == "conflict"
    assert row["reasons"] == ["possible_date_or_title_change"]
    assert row["candidate_ids"] == ["existing-youth"]
    incoming_id = preview["valid"][0]["id"]
    linked_only = importer.import_from_source(
        source, existing_path=target, reviewed_links={incoming_id: "existing-youth"}
    )
    assert linked_only["reconciliation"]["rows"][0]["resolved"] is False
    assert linked_only["reconciliation"]["rows"][0]["diffs"][0]["field"] == "date"
    assert _publish(monkeypatch, source, target, "OWNER-NEW") == 2

    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(source),
        "--output",
        str(target),
        "--approval-ref",
        "OWNER-NEW",
        "--confirm-approved",
        "--link-existing",
        f"{incoming_id}=existing-youth",
        "--approve-change",
        incoming_id,
    )
    assert rc == 0
    events = _target_events(target)
    assert len(events) == 1
    updated = events[0]
    assert updated["id"] == "existing-youth"
    assert updated["date"] == "2027-06-02"
    assert updated["end_date"] == "2027-06-02"
    assert updated["media"]["poster"] == POSTER
    assert updated["media"]["gallery"] == [{"image": POSTER, "alt": "Owner gallery"}]
    assert updated["external_links"]["tiktok"]["url"] == "https://example.test"
    assert updated["approval_ref"] == "OWNER-OLD"
    assert updated["approved_at"] == "2026-12-01T00:00:00Z"
    assert updated["use_site_youtube"] is True


def test_c1_missing_records_are_preserved_in_proposed_merge(tmp_path):
    target = tmp_path / "events.json"
    existing = [
        _event("Event A", "2027-03-01"),
        _event("Event B", "2027-04-01"),
    ]
    for index, event in enumerate(existing):
        event["id"] = f"existing-{index}"
        event.update(
            {
                "published": True,
                "editorial": "approved",
                "admin_state": "scheduled",
                "use_site_youtube": False,
                "use_site_facebook": False,
                "use_site_directions": False,
            }
        )
    target.write_text(json.dumps({"events": existing}), encoding="utf-8")
    source = _write_planner(
        tmp_path / "only-c.json",
        [_event("Event C", "2027-05-01")],
        coverage={"scope": "full", "start": "2027-01-01", "end": "2027-12-31"},
    )
    preview = importer.import_from_source(source, existing_path=target)
    proposed = preview["proposed_events"]
    assert [event["id"] for event in proposed[:2]] == ["existing-0", "existing-1"]
    assert len(proposed) == 3
    assert preview["reconciliation"]["counts"]["new"] == 1


def test_c1_sessions_and_recurring_rows_are_held_not_published_as_annual(
    monkeypatch, tmp_path
):
    target = tmp_path / "events.json"
    session_source = _write_planner(
        tmp_path / "session.json",
        [
            _event(
                "Youth Session",
                "2027-07-01",
                parent_event_id="some-parent",
            )
        ],
        coverage={"scope": "partial", "start": "2027-01-01", "end": "2027-12-31"},
    )
    preview = importer.import_from_source(session_source, existing_path=target)
    row = preview["reconciliation"]["rows"][0]
    assert row["classification"] == "conflict"
    assert row["reasons"] == ["non_annual_classification_requires_existing_model"]
    assert preview["proposed_events"] == []
    assert _publish(monkeypatch, session_source, target, "OWNER-C1") == 2
    assert not target.exists()

    recurring_source = _write_planner(
        tmp_path / "recurring.json",
        [
            _event(
                "Weekly Prayer",
                "2027-07-02",
                recurrence="weekly",
                recurrence_type="weekly",
            )
        ],
        coverage={"scope": "partial", "start": "2027-01-01", "end": "2027-12-31"},
    )
    recurring_preview = importer.import_from_source(recurring_source, existing_path=target)
    assert recurring_preview["reconciliation"]["rows"][0]["resolved"] is False
    assert _publish(monkeypatch, recurring_source, target, "OWNER-C1") == 2
    assert not target.exists()

    explicit_session = _write_planner(
        tmp_path / "explicit-session.json",
        [_event("Explicit Session", "2027-07-03", classification="session")],
        coverage={"scope": "partial", "start": "2027-01-01", "end": "2027-12-31"},
    )
    explicit_preview = importer.import_from_source(explicit_session, existing_path=target)
    assert explicit_preview["valid"][0]["classification"] == "session"
    assert explicit_preview["reconciliation"]["rows"][0]["resolved"] is False
    assert _publish(monkeypatch, explicit_session, target, "OWNER-C1") == 2
    assert not target.exists()


def test_c1_stale_source_and_canonical_revisions_are_blocked(
    monkeypatch, tmp_path
):
    target = tmp_path / "events.json"
    target.write_bytes(LIVE_EVENTS.read_bytes())
    original_target_bytes = target.read_bytes()
    source = _write_planner(
        tmp_path / "events_2027.json",
        [_event("Event A", "2027-03-01")],
        coverage={"scope": "partial", "start": "2027-01-01", "end": "2027-12-31"},
    )
    report_path = tmp_path / "report.json"
    staged_path = tmp_path / "staged.json"
    rc = _run(
        monkeypatch,
        "--dry-run",
        "--input",
        str(source),
        "--report-output",
        str(report_path),
        "--staged-output",
        str(staged_path),
    )
    assert rc == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["canonical_revision"] == hashlib.sha256(
        original_target_bytes
    ).hexdigest()

    changed_payload = json.loads(target.read_text(encoding="utf-8"))
    changed_payload["events"].append({"id": "manual-change", "published": False})
    modified_target_bytes = json.dumps(changed_payload).encode("utf-8")
    target.write_bytes(modified_target_bytes)
    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(source),
        "--output",
        str(target),
        "--approval-ref",
        "OWNER-C1",
        "--confirm-approved",
        "--reviewed-report",
        str(report_path),
    )
    assert rc == 2
    assert target.read_bytes() == modified_target_bytes

    _write_planner(
        source,
        [_event("Event A", "2027-03-02")],
        coverage={"scope": "partial", "start": "2027-01-01", "end": "2027-12-31"},
    )
    stale_target = tmp_path / "target.json"
    stale_target.write_bytes(original_target_bytes)
    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(source),
        "--output",
        str(stale_target),
        "--approval-ref",
        "OWNER-C1",
        "--confirm-approved",
        "--reviewed-report",
        str(report_path),
    )
    assert rc == 2
    assert stale_target.read_bytes() == original_target_bytes


def test_c1_missing_coverage_and_failed_build_leave_target_unchanged(
    monkeypatch, tmp_path
):
    target = tmp_path / "events.json"
    target.write_bytes(LIVE_EVENTS.read_bytes())
    original_bytes = target.read_bytes()
    no_coverage = _write_planner(
        tmp_path / "no-coverage.json",
        [_event("Event A", "2027-03-01")],
    )
    assert _publish(monkeypatch, no_coverage, target, "OWNER-C1") == 2
    assert target.read_bytes() == original_bytes

    broken_media = _write_planner(
        tmp_path / "broken-media.json",
        [
            {
                "activity": "Event B",
                "title": "Event B",
                "date": "2027-04-01",
                "end_date": "2027-04-01",
            }
        ],
        coverage={"scope": "partial", "start": "2027-01-01", "end": "2027-12-31"},
    )
    assert _publish(monkeypatch, broken_media, target, "OWNER-C1") == 1
    assert target.read_bytes() == original_bytes
    assert _target_events(target)[0]["id"] == "his-touch-worship-experience-2026"
