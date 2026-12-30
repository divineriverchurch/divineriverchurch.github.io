#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scripts.import_annual_planner as importer
from scripts.event_lifecycle import (
    compute_event_collections,
    compute_event_status,
    load_event_policy,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_JSON = PROJECT_ROOT / "src" / "data" / "events_2026.json"


def _future_planner(tmp_path: Path) -> Path:
    path = tmp_path / "events_2027.json"
    path.write_text(
        json.dumps(
            {
                "year": 2027,
                "count": 2,
                "coverage": {
                    "scope": "partial",
                    "start": "2027-01-01",
                    "end": "2027-12-31",
                },
                "events": [
                    {
                        "activity": "Future Year Prayer",
                        "title": "Future Year Prayer",
                        "date": "2027-03-12",
                        "end_date": "2027-03-12",
                        "media": {
                            "poster": "assets/images/events/2026-10-19 20.36.21.jpeg",
                            "poster_alt": "Future Year Prayer poster",
                            "gallery": [],
                        },
                    },
                    {
                        "activity": "Watch Night",
                        "title": "Watch Night",
                        "date": "2027-12-30",
                        "end_date": "2028-01-02",
                        "media": {
                            "poster": "assets/images/events/2026-10-19 20.36.21.jpeg",
                            "poster_alt": "Watch Night poster",
                            "gallery": [],
                        },
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def _run(monkeypatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["import_annual_planner.py", *args])
    return importer.main()


def test_correction1_json_future_year_calendar_imports_and_publishes(
    monkeypatch, tmp_path
):
    source = _future_planner(tmp_path)
    result = importer.import_from_json(json_path=source)
    assert result["source_format"] == "json"
    assert result["source_year"] == 2027
    assert result["declared_year"] == 2027
    assert result["declared_count"] == 2
    assert result["count_mismatch"] is False
    assert result["is_test_fixture"] is False
    assert [row["date"] for row in result["valid"]] == [
        "2027-03-12",
        "2027-12-30",
    ]
    assert result["valid"][1]["end_date"] == "2028-01-02"
    assert result["valid"][1]["source_year"] == 2027

    target = tmp_path / "events.json"
    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(source),
        "--output",
        str(target),
        "--approval-ref",
        "OWNER-APPROVED-C1",
        "--confirm-approved",
    )
    assert rc == 0
    events = json.loads(target.read_text(encoding="utf-8"))["events"]
    assert len(events) == 2
    assert all(event["published"] is True for event in events)
    assert all(event["approval_ref"] == "OWNER-APPROVED-C1" for event in events)
    assert all(event["source_year"] == 2027 for event in events)


def test_correction1_json_infers_missing_year_from_future_dates(tmp_path):
    path = tmp_path / "events_2028.json"
    path.write_text(
        json.dumps(
            {
                "events": [
                    {
                        "activity": "New Year Prayer",
                        "date": "2028-01-02",
                        "end_date": "2028-01-02",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    result = importer.import_from_source(path)
    assert result["source_year"] == 2028
    assert len(result["valid"]) == 1


def test_correction1_future_calendar_allows_next_year_rows_but_not_beyond(
    tmp_path,
):
    next_year = tmp_path / "next-year.json"
    next_year.write_text(
        json.dumps(
            {
                "year": 2027,
                "count": 1,
                "events": [
                    {
                        "activity": "Early 2028 Prayer",
                        "date": "2028-01-05",
                        "end_date": "2028-01-05",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    allowed = importer.import_from_source(next_year)
    assert len(allowed["valid"]) == 1
    assert allowed["year_mismatches"] == []

    too_far = tmp_path / "too-far.json"
    too_far.write_text(
        json.dumps(
            {
                "year": 2027,
                "count": 1,
                "events": [
                    {
                        "activity": "Too Far Prayer",
                        "date": "2029-01-05",
                        "end_date": "2029-01-05",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rejected = importer.import_from_source(too_far)
    assert rejected["valid"] == []
    assert rejected["year_mismatches"][0]["reason"] == "date outside declared planner year"


def test_correction1_malformed_json_rows_and_declared_values_are_rejected(
    tmp_path,
):
    malformed_row = tmp_path / "malformed-row.json"
    malformed_row.write_text(
        json.dumps({"year": 2027, "count": 2, "events": [None]}),
        encoding="utf-8",
    )
    with pytest.raises(importer.PlannerImportError, match="row 1 must be an object"):
        importer.import_from_source(malformed_row)

    malformed_year = tmp_path / "malformed-year.json"
    malformed_year.write_text(
        json.dumps({"year": "2027", "events": []}), encoding="utf-8"
    )
    with pytest.raises(importer.PlannerImportError, match="integer"):
        importer.import_from_source(malformed_year)

    malformed_count = tmp_path / "malformed-count.json"
    malformed_count.write_text(
        json.dumps({"year": 2027, "count": -1, "events": []}),
        encoding="utf-8",
    )
    with pytest.raises(importer.PlannerImportError, match="integer"):
        importer.import_from_source(malformed_count)

    conflicting_metadata = tmp_path / "conflicting-metadata.json"
    conflicting_metadata.write_text(
        json.dumps(
            {
                "year": 2027,
                "count": 1,
                "events": [
                    {
                        "activity": "Mismatch",
                        "date": "2027-03-01",
                        "end_date": "2027-03-01",
                        "source_year": 2026,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    conflict = importer.import_from_source(conflicting_metadata)
    assert conflict["valid"] == []
    assert conflict["year_mismatches"][0]["reason"] == "row source_year disagrees with planner year"


def test_correction1_reserialized_fixture_and_explicit_metadata_stay_blocked(
    monkeypatch, tmp_path
):
    fixture_payload = json.loads(FIXTURE_JSON.read_text(encoding="utf-8"))
    reserialized = tmp_path / "reserialized-2027.json"
    reserialized.write_text(
        json.dumps(
            {"year": 2027, "count": len(fixture_payload["events"]), "events": fixture_payload["events"]},
            indent=4,
        ),
        encoding="utf-8",
    )
    fixture_result = importer.import_from_source(reserialized)
    assert fixture_result["is_test_fixture"] is True

    target = tmp_path / "fixture-output.json"
    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(reserialized),
        "--output",
        str(target),
        "--approval-ref",
        "OWNER-APPROVED-C1",
        "--confirm-approved",
    )
    assert rc == 2
    assert not target.exists()

    explicit = tmp_path / "explicit-fixture.json"
    explicit.write_text(
        json.dumps(
            {
                "year": 2027,
                "count": 1,
                "events": [
                    {
                        "activity": "Explicit Fixture",
                        "date": "2027-03-01",
                        "end_date": "2027-03-01",
                        "is_test_fixture": True,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    explicit_result = importer.import_from_source(explicit)
    assert explicit_result["is_test_fixture"] is True
    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(explicit),
        "--output",
        str(target),
        "--approval-ref",
        "OWNER-APPROVED-C1",
        "--confirm-approved",
    )
    assert rc == 2
    assert not target.exists()


def test_correction1_count_mismatch_and_unknown_fields_block_publish(
    monkeypatch, tmp_path
):
    mismatch = _future_planner(tmp_path)
    payload = json.loads(mismatch.read_text(encoding="utf-8"))
    payload["count"] = 9
    mismatch.write_text(json.dumps(payload), encoding="utf-8")
    target = tmp_path / "mismatch-output.json"
    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(mismatch),
        "--output",
        str(target),
        "--approval-ref",
        "OWNER-APPROVED-C1",
        "--confirm-approved",
    )
    assert rc == 2
    assert not target.exists()

    unknown = tmp_path / "unknown-field.json"
    unknown.write_text(
        json.dumps(
            {
                "year": 2027,
                "count": 1,
                "events": [
                    {
                        "activity": "Unknown Field",
                        "date": "2027-03-01",
                        "end_date": "2027-03-01",
                        "unexpected_public_field": "must not leak",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(unknown),
        "--output",
        str(target),
        "--approval-ref",
        "OWNER-APPROVED-C1",
        "--confirm-approved",
    )
    assert rc == 2
    assert not target.exists()


def test_correction1_approved_future_year_event_lifecycle_uses_kampala_calendar():
    policy = load_event_policy()
    kampala = ZoneInfo("Africa/Kampala")
    event = {
        "id": "approved-2027-event",
        "title": "Approved 2027 Event",
        "date": "2027-01-15",
        "end_date": "2027-01-16",
        "published": True,
        "editorial": "approved",
        "admin_state": "scheduled",
    }
    before_window = datetime(2026, 11, 14, 23, 59, tzinfo=kampala)
    at_window = datetime(2026, 11, 15, 0, 0, tzinfo=kampala)
    assert compute_event_status(event, policy, before_window)["temporal"] == "Scheduled"
    assert compute_event_status(event, policy, at_window)["temporal"] == "Upcoming"
    collections = compute_event_collections([event], policy, at_window)
    assert [item["id"] for item in collections["upcoming"]] == ["approved-2027-event"]
    assert collections["previous"] == []
