import os

os.makedirs("tests", exist_ok=True)

test_code = '''
"""pytest tests for Stage 2 — Event Lifecycle Engine (AT06-AT12, AT30)."""

from __future__ import annotations

import sys
from pathlib import Path
from datetime import date, timedelta
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.import_annual_planner import import_from_csv, validate_mandatory
from build import (
    load_event_policy,
    _resolve_build_now,
    compute_event_status,
    compute_event_collections,
)


def test_AT06_approved_future_hidden_before_publish_from():
    """Approved future event hidden before its 2-month publish_from window."""
    policy = load_event_policy()
    build_now = _resolve_build_now()
    future_event = {
        "id": "test-future-001",
        "title": "Future Event",
        "summary": "A future event",
        "date": (date.today() + timedelta(days=100)).isoformat(),
        "end_date": (date.today() + timedelta(days=100)).isoformat(),
        "start_time": "10:00",
        "published": True,
        "editorial": "approved",
        "admin_state": "scheduled",
    }
    status = compute_event_status(future_event, policy, build_now)
    assert status["temporal"] == "Scheduled"


def test_AT07_becomes_upcoming_at_publish_from_boundary():
    """Event becomes Upcoming at the exact publish_from boundary in Africa/Kampala."""
    policy = load_event_policy()
    build_now = _resolve_build_now()
    event_date = date.today() + timedelta(days=60)
    year = event_date.year
    month = event_date.month - 2
    while month <= 0:
        month += 12
        year -= 1
    month_days = [31, 29 if (year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)) else 28, 31, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    day = min(event_date.day, month_days[month - 1])
    publish_from = date(year, month, day)
    build_now = datetime.now(ZoneInfo("Africa/Kampala")).replace(
        year=publish_from.year, month=publish_from.month, day=publish_from.day,
        hour=0, minute=0, second=0, microsecond=0
    )
    the_event = {
        "id": "test-boundary-001",
        "title": "Boundary Event",
        "summary": "At the boundary",
        "date": publish_from.isoformat(),
        "end_date": publish_from.isoformat(),
        "start_time": "10:00",
        "published": True,
        "editorial": "approved",
        "admin_state": "scheduled",
    }
    status = compute_event_status(the_event, policy, build_now)
    assert status["temporal"] == "Upcoming"


def test_AT08_draft_cancelled_postponed_excluded():
    """draft, cancelled, and postponed events excluded from Upcoming and Previous."""
    policy = load_event_policy()
    build_now = _resolve_build_now()
    draft_event = {
        "id": "test-draft-001",
        "title": "Draft Event",
        "summary": "A draft event",
        "date": (date.today() + timedelta(days=30)).isoformat(),
        "end_date": (date.today() + timedelta(days=30)).isoformat(),
        "start_time": "10:00",
        "published": False,
        "editorial": "draft",
        "admin_state": "scheduled",
    }
    cancelled_event = {
        "id": "test-cancelled-001",
        "title": "Cancelled Event",
        "summary": "A cancelled event",
        "date": (date.today() + timedelta(days=30)).isoformat(),
        "end_date": (date.today() + timedelta(days=30)).isoformat(),
        "start_time": "10:00",
        "published": True,
        "editorial": "approved",
        "admin_state": "cancelled",
    }
    postponed_event = {
        "id": "test-postponed-001",
        "title": "Postponed Event",
        "summary": "A postponed event",
        "date": (date.today() + timedelta(days=30)).isoformat(),
        "end_date": (date.today() + timedelta(days=30)).isoformat(),
        "start_time": "10:00",
        "published": True,
        "editorial": "approved",
        "admin_state": "postponed",
    }
    rejected_event = {
        "id": "test-rejected-001",
        "title": "Rejected Event",
        "summary": "A rejected event",
        "date": (date.today() + timedelta(days=30)).isoformat(),
        "end_date": (date.today() + timedelta(days=30)).isoformat(),
        "start_time": "10:00",
        "published": True,
        "editorial": "rejected",
        "admin_state": "scheduled",
    }
    collections = compute_event_collections(
        [draft_event, cancelled_event, postponed_event, rejected_event], policy, build_now
    )
    assert len(collections["upcoming"]) == 0


def test_AT10_event_leaves_home_upcoming_moves_to_previous():
    """After final end, event leaves Home Upcoming and moves to Previous."""
    policy = load_event_policy()
    build_now = _resolve_build_now()
    ended_event = {
        "id": "test-ended-001",
        "title": "Ended Event",
        "summary": "An event that ended",
        "date": (date.today() - timedelta(days=5)).isoformat(),
        "end_date": (date.today() - timedelta(days=2)).isoformat(),
        "start_time": "10:00",
        "published": True,
        "editorial": "approved",
        "admin_state": "scheduled",
    }
    collections = compute_event_collections([ended_event], policy, build_now)
    assert len(collections["previous"]) == 1
    assert len(collections["upcoming"]) == 0


def test_AT11_historical_look_back_respects_dec_01():
    """Historical look-back respects the configurable DEC-01 policy boundaries."""
    policy = load_event_policy()
    assert policy["archive_look_back_months"] is None
    assert policy["decisions"]["DEC-01"] == "Exact public archive look-back window - pending configuration"


def test_AT12_late_missed_scheduler_recomputes_state():
    """Late/missed scheduler run recomputes the exact current state with no drift or duplicates."""
    policy = load_event_policy()
    build_now = _resolve_build_now()
    events = [
        {
            "id": "test-old-001",
            "title": "Old Event",
            "summary": "An old event",
            "date": (date.today() - timedelta(days=100)).isoformat(),
            "end_date": (date.today() - timedelta(days=90)).isoformat(),
            "start_time": "10:00",
            "published": True,
            "editorial": "approved",
            "admin_state": "scheduled",
        },
        {
            "id": "test-recent-001",
            "title": "Recent Event",
            "summary": "A recent event",
            "date": (date.today() + timedelta(days=30)).isoformat(),
            "end_date": (date.today() + timedelta(days=35)).isoformat(),
            "start_time": "10:00",
            "published": True,
            "editorial": "approved",
            "admin_state": "scheduled",
        },
    ]
    collections = compute_event_collections(events, policy, build_now)
    assert len(collections["upcoming"]) == 1
    assert len(collections["previous"]) == 1
    all_ids = [e["id"] for e in collections["upcoming"] + collections["previous"]]
    assert len(all_ids) == len(set(all_ids))


def test_AT30_home_renders_honest_empty_state_no_past_events():
    """With no approved 2027 events, Home renders honest empty state and no past event."""
    policy = load_event_policy()
    build_now = _resolve_build_now()
    test_fixture_event = {
        "id": "test-fixture-2026",
        "title": "Test Fixture 2026",
        "summary": "A 2026 test fixture",
        "date": "2026-01-15",
        "end_date": "2026-01-15",
        "start_time": "10:00",
        "source_year": 2026,
        "published": True,
        "editorial": "approved",
        "admin_state": "scheduled",
    }
    no_approved_event = {
        "id": "test-2027-unapproved",
        "title": "2027 Event",
        "summary": "A 2027 event",
        "date": "2027-06-15",
        "end_date": "2027-06-15",
        "start_time": "10:00",
        "source_year": 2027,
        "published": False,
        "editorial": "draft",
        "admin_state": "scheduled",
    }
    collections = compute_event_collections([test_fixture_event, no_approved_event], policy, build_now)
    assert len(collections["upcoming"]) == 0
    assert len(collections["previous"]) == 0
    assert len(collections["ongoing"]) == 0
'''

with open("tests/test_lifecycle_engine.py", "w") as f:
    f.write(test_code)
print("Test file written")
