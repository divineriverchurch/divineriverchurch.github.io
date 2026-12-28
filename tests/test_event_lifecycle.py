"""pytest tests for Stage 2 — Event Lifecycle Engine (AT06-AT12, AT30)."""

from __future__ import annotations

import sys
from pathlib import Path
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.event_lifecycle import (
    load_event_policy,
    _resolve_build_now,
    _resolve_look_back_months,
    compute_event_status,
    compute_event_collections,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
KAMPALA = ZoneInfo("Africa/Kampala")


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
        "date": event_date.isoformat(),
        "end_date": event_date.isoformat(),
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
        "historical_approved": True,
        "editorial": "approved",
        "admin_state": "scheduled",
    }
    collections = compute_event_collections([ended_event], policy, build_now)
    assert len(collections["previous"]) == 1
    assert len(collections["upcoming"]) == 0


def test_AT11_historical_look_back_respects_dec_01():
    """Historical look-back resolves DEC-01 to the approved 3-month window."""
    policy = load_event_policy()
    assert policy["archive_look_back_months"] == 3
    assert policy["decisions"]["DEC-01"]["archive_look_back_months"] == 3
    assert _resolve_look_back_months(policy) == 3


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
            "historical_approved": True,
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


def _completed_event(event_id: str, final_date: str) -> dict:
    return {
        "id": event_id,
        "title": event_id,
        "date": final_date,
        "end_date": final_date,
        "start_time": "10:00",
        "published": True,
        "historical_approved": True,
        "editorial": "approved",
        "admin_state": "scheduled",
    }


def test_WP2_previous_and_archive_split_on_build_date():
    """His Touch stays in Previous; a 2026-08-01 event moves to Archive."""
    policy = load_event_policy()
    build_now = datetime(2026, 12, 21, 12, 0, tzinfo=KAMPALA)
    his_touch = _completed_event("his-touch-worship-experience-2026", "2026-10-25")
    boundary = _completed_event("archive-boundary", "2026-09-21")
    older = _completed_event("archive-older", "2026-08-01")

    collections = compute_event_collections(
        [his_touch, boundary, older], policy, build_now
    )

    assert [event["id"] for event in collections["previous"]] == [
        "his-touch-worship-experience-2026",
        "archive-boundary",
    ]
    assert [event["id"] for event in collections["archived"]] == ["archive-older"]
    assert collections["archived"][0]["archive_year"] == "2026"


def test_WP2_archive_window_uses_calendar_months_with_month_end_clamping():
    policy = load_event_policy()
    build_now = datetime(2026, 5, 31, 12, 0, tzinfo=KAMPALA)

    collections = compute_event_collections(
        [
            _completed_event("inside-clamped-window", "2026-02-28"),
            _completed_event("outside-clamped-window", "2026-02-27"),
        ],
        policy,
        build_now,
    )

    assert [event["id"] for event in collections["previous"]] == [
        "inside-clamped-window"
    ]
    assert [event["id"] for event in collections["archived"]] == [
        "outside-clamped-window"
    ]


def test_WP2_look_back_override_keeps_backwards_compatible_behaviour():
    policy = load_event_policy()
    build_now = datetime(2026, 12, 21, 12, 0, tzinfo=KAMPALA)
    events = [
        _completed_event("recent", "2026-12-01"),
        _completed_event("older", "2026-08-01"),
    ]

    no_window = dict(policy, archive_look_back_months=None, decisions={})
    collections = compute_event_collections(events, no_window, build_now)
    assert len(collections["previous"]) == 2
    assert collections["archived"] == []

    one_month = dict(policy, archive_look_back_months=1, decisions={})
    collections = compute_event_collections(events, one_month, build_now)
    assert [event["id"] for event in collections["previous"]] == ["recent"]
    assert [event["id"] for event in collections["archived"]] == ["older"]


def test_WP2_event_refresh_workflow_is_valid_yaml():
    yaml = pytest.importorskip("yaml")
    workflow_path = (
        PROJECT_ROOT / ".github" / "workflows" / "event-lifecycle-refresh.yml"
    )
    text = workflow_path.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)

    triggers = workflow.get("on", workflow.get(True))
    assert "schedule" in triggers
    assert "workflow_dispatch" in triggers
    assert triggers["schedule"] == [{"cron": "0 0 * * *"}]

    assert "actions/checkout@" in text
    assert "actions/setup-python@" in text
    assert "python3 build.py" in text
    assert "CLOUDFLARE_DEPLOY_HOOK_URL" in text
    assert "env.CLOUDFLARE_DEPLOY_HOOK_URL != ''" in text
    assert "git commit" not in text
    assert "git push" not in text
    assert "ghp_" not in text
    assert "github_pat_" not in text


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


def test_Task2_disallowed_states_are_excluded_even_when_published():
    policy = load_event_policy()
    build_now = datetime(2026, 12, 23, 12, 0, tzinfo=KAMPALA)
    records = [
        {"editorial": "draft"},
        {"editorial": "pending_review"},
        {"editorial": "pending review"},
        {"editorial": "rejected"},
        {"editorial": "withheld"},
        {"admin_state": "cancelled"},
        {"admin_state": "postponed"},
        {"status": "test"},
        {"admin_state": "unknown_state"},
    ]
    events = [
        {
            "id": f"state-{index}",
            "title": f"State {index}",
            "date": "2026-12-23",
            "end_date": "2026-12-23",
            "published": True,
            **record,
        }
        for index, record in enumerate(records)
    ]
    collections = compute_event_collections(events, policy, build_now)
    assert all(not values for values in collections.values())


def test_Task2_date_only_event_is_active_on_its_date():
    policy = load_event_policy()
    event = {
        "id": "date-only",
        "title": "Date Only",
        "date": "2026-12-23",
        "end_date": "2026-12-23",
        "published": True,
        "historical_approved": True,
        "editorial": "approved",
        "admin_state": "scheduled",
    }
    on_date = compute_event_collections(
        [event],
        policy,
        datetime(2026, 12, 23, 0, 0, tzinfo=KAMPALA),
    )
    assert [item["id"] for item in on_date["ongoing"]] == ["date-only"]
    last_second = compute_event_collections(
        [event],
        policy,
        datetime(2026, 12, 23, 23, 59, 59, tzinfo=KAMPALA),
    )
    assert [item["id"] for item in last_second["ongoing"]] == ["date-only"]
    next_midnight = compute_event_collections(
        [event],
        policy,
        datetime(2026, 12, 24, 0, 0, tzinfo=KAMPALA),
    )
    assert [item["id"] for item in next_midnight["previous"]] == ["date-only"]
