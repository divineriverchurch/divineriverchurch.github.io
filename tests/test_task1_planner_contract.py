#!/usr/bin/env python3
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scripts.import_annual_planner as importer

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LIVE_EVENTS = PROJECT_ROOT / "src" / "data" / "events.json"


def _run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["import_annual_planner.py", *args])
    return importer.main()


def _planner(tmp_path: Path) -> Path:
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
                        "activity": "Youth Conference",
                        "title": "Youth Conference",
                        "date": "2027-06-01",
                        "end_date": "2027-06-01",
                        "media": {
                            "poster": "assets/images/events/2026-10-19 20.36.21.jpeg",
                            "poster_alt": "Youth Conference poster",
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


def test_task1_json_contract_and_year_crossing(tmp_path):
    result = importer.import_from_source(_planner(tmp_path))
    assert result["source_year"] == 2027
    assert result["declared_count"] == 2
    assert result["count_mismatch"] is False
    assert len(result["valid"]) == 2
    crossing = result["valid"][1]
    assert crossing["date"] == "2027-12-30"
    assert crossing["end_date"] == "2028-01-02"
    assert crossing["source_year"] == 2027
    assert crossing["source_ref"].startswith("events_2027_row_")
    assert crossing["id"] == importer.make_stable_id(crossing)


def test_task1_count_mismatch_is_reported(tmp_path):
    path = _planner(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["count"] = 9
    path.write_text(json.dumps(payload), encoding="utf-8")
    result = importer.import_from_source(path)
    assert result["count_mismatch"] is True
    assert result["actual_count"] == 2


def test_task1_renamed_fixture_stays_blocked(monkeypatch, tmp_path):
    renamed = tmp_path / "renamed_planner_source.csv"
    shutil.copyfile(PROJECT_ROOT / "src/data/events_2026.csv", renamed)
    result = importer.import_from_source(renamed)
    assert result["is_test_fixture"] is True
    output = tmp_path / "events.json"
    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(renamed),
        "--output",
        str(output),
        "--approval-ref",
        "OWNER-APPROVED-42",
        "--confirm-approved",
    )
    assert rc == 2
    assert not output.exists()


def test_task1_approved_publish_preserves_existing_events(monkeypatch, tmp_path):
    target = tmp_path / "events.json"
    shutil.copyfile(LIVE_EVENTS, target)
    original = json.loads(target.read_text(encoding="utf-8"))["events"]
    before_ids = {event["id"] for event in original}

    rc = _run(
        monkeypatch,
        "--publish",
        "--input",
        str(_planner(tmp_path)),
        "--output",
        str(target),
        "--approval-ref",
        "OWNER-APPROVED-42",
        "--confirm-approved",
    )

    assert rc == 0
    merged = json.loads(target.read_text(encoding="utf-8"))["events"]
    merged_ids = {event["id"] for event in merged}
    assert before_ids <= merged_ids
    assert len(merged) == len(original) + 2
    assert all(
        event.get("approval_ref") == "OWNER-APPROVED-42"
        for event in merged
        if event["id"] not in before_ids
    )
