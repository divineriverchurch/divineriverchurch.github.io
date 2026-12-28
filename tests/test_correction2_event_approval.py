"""Correction 2 tests for unified lifecycle approval and historical eligibility."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build
from scripts.event_lifecycle import (
    HISTORICAL_APPROVAL_FIELD,
    compute_event_collections,
    compute_event_status,
    load_event_policy,
)

KAMPALA = ZoneInfo("Africa/Kampala")
UTC = ZoneInfo("UTC")
HIS_TOUCH_ID = "his-touch-worship-experience-2026"


def _event(**overrides):
    event = {
        "id": "correction2-event",
        "title": "Correction 2 Event",
        "date": "2026-12-23",
        "end_date": "2026-12-23",
        "published": True,
        "editorial": "approved",
        "admin_state": "scheduled",
    }
    event.update(overrides)
    return event


def _collections(events, build_now):
    return compute_event_collections(events, load_event_policy(), build_now)


def _all_ids(collections):
    return [
        event["id"]
        for key in ("upcoming", "ongoing", "previous", "archived")
        for event in collections[key]
    ]


def test_correction2_date_only_transition_chain_crosses_month_end_and_utc():
    policy = load_event_policy()
    event = _event(
        id="date-only-chain",
        date="2027-03-31",
        end_date="2027-03-31",
        historical_approved=True,
    )

    assert compute_event_status(
        event,
        policy,
        datetime(2027, 3, 4, 12, 0, tzinfo=KAMPALA),
    )["publish_from"] == "2027-01-31"

    before_opening = datetime(2027, 1, 30, 20, 59, 59, tzinfo=UTC)
    at_opening = datetime(2027, 1, 30, 21, 0, 0, tzinfo=UTC)
    at_start = datetime(2027, 3, 30, 21, 0, 0, tzinfo=UTC)
    last_second = datetime(2027, 3, 31, 20, 59, 59, tzinfo=UTC)
    at_final_end = datetime(2027, 3, 31, 21, 0, 0, tzinfo=UTC)

    assert _all_ids(_collections([event], before_opening)) == []
    assert compute_event_status(event, policy, before_opening)["temporal"] == "Scheduled"

    assert _all_ids(_collections([event], at_opening)) == ["date-only-chain"]
    assert [e["id"] for e in _collections([event], at_opening)["upcoming"]] == [
        "date-only-chain"
    ]

    assert [e["id"] for e in _collections([event], at_start)["ongoing"]] == [
        "date-only-chain"
    ]
    assert compute_event_status(event, policy, at_start)["is_visible_on_home"] is True

    assert [e["id"] for e in _collections([event], last_second)["ongoing"]] == [
        "date-only-chain"
    ]
    assert [e["id"] for e in _collections([event], at_final_end)["previous"]] == [
        "date-only-chain"
    ]
    assert compute_event_status(event, policy, at_final_end)["temporal"] == "Previous"

    clamped_event = _event(
        id="clamped-default",
        date="2027-01-31",
        end_date="2027-01-31",
    )
    assert compute_event_status(
        clamped_event,
        policy,
        datetime(2026, 11, 1, 12, 0, tzinfo=KAMPALA),
    )["publish_from"] == "2026-11-30"


def test_correction2_overnight_and_multiday_transition_chain():
    policy = load_event_policy()
    overnight = _event(
        id="overnight-chain",
        date="2027-05-05",
        end_date="2027-05-05",
        start_time="22:00",
        end_time="02:00",
        historical_approved=True,
    )

    assert compute_event_status(
        overnight,
        policy,
        datetime(2027, 3, 4, 23, 59, tzinfo=KAMPALA),
    )["temporal"] == "Scheduled"
    assert compute_event_status(
        overnight,
        policy,
        datetime(2027, 3, 5, 0, 0, tzinfo=KAMPALA),
    )["temporal"] == "Upcoming"
    assert compute_event_status(
        overnight,
        policy,
        datetime(2027, 5, 5, 22, 0, tzinfo=KAMPALA),
    )["temporal"] == "Ongoing"
    assert compute_event_status(
        overnight,
        policy,
        datetime(2027, 5, 6, 1, 59, 59, tzinfo=KAMPALA),
    )["temporal"] == "Ongoing"
    final_status = compute_event_status(
        overnight,
        policy,
        datetime(2027, 5, 6, 2, 0, tzinfo=KAMPALA),
    )
    assert final_status["temporal"] == "Previous"
    assert final_status["end_at"] == "2027-05-06T02:00:00+03:00"

    multiday = _event(
        id="multiday-gap",
        date="2027-07-09",
        end_date="2027-07-12",
        historical_approved=True,
        sessions=[
            {
                "session_id": "night-1",
                "programme_day_id": "day-1",
                "start_at": "2027-07-09T20:00:00+03:00",
                "end_at": "2027-07-10T04:00:00+03:00",
            },
            {
                "session_id": "night-2",
                "programme_day_id": "day-2",
                "start_at": "2027-07-11T20:00:00+03:00",
                "end_at": "2027-07-12T04:00:00+03:00",
            },
        ],
    )
    assert compute_event_status(
        multiday,
        policy,
        datetime(2027, 7, 10, 12, 0, tzinfo=KAMPALA),
    )["temporal"] == "Ongoing"
    assert compute_event_status(
        multiday,
        policy,
        datetime(2027, 7, 12, 4, 0, tzinfo=KAMPALA),
    )["temporal"] == "Previous"


@pytest.mark.parametrize(
    "field,value",
    [
        ("editorial", "mystery_state"),
        ("editorial", "unverified"),
        ("editorial_status", "mystery_state"),
        ("review_status", "unverified"),
        ("approval_status", "mystery_state"),
        ("status", "mystery_state"),
        ("status", "unverified"),
        ("admin_state", "mystery_state"),
        ("editorial", "pending"),
        ("editorial", "pending review"),
        ("approval_status", "pending_review"),
        ("status", "withheld"),
        ("editorial", "test"),
    ],
)
def test_correction2_unknown_and_disallowed_aliases_fail_closed(field, value):
    policy = load_event_policy()
    build_now = datetime(2026, 12, 23, 12, 0, tzinfo=KAMPALA)
    event = _event(**{field: value})

    status = compute_event_status(event, policy, build_now)
    assert status["temporal"] == "Excluded"
    assert status["is_public_eligible"] is False
    assert status["diagnostics"]
    assert _all_ids(_collections([event], build_now)) == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"editorial": "approved", "review_status": "draft"},
        {"editorial": "approved", "approval_status": "pending"},
        {"editorial": "approved", "editorial_status": "rejected"},
        {"status": "approved", "editorial": "draft"},
        {"published": False, "editorial": "approved", "admin_state": "scheduled"},
        {"published": True, "editorial": "draft", "admin_state": "scheduled"},
        {"published": True, "editorial": "approved", "admin_state": "cancelled"},
        {"published": "true", "editorial": "approved", "admin_state": "scheduled"},
    ],
)
def test_correction2_conflicting_flags_excluded_from_every_collection(overrides):
    policy = load_event_policy()
    build_now = datetime(2026, 12, 23, 12, 0, tzinfo=KAMPALA)
    event = _event(**overrides)

    status = compute_event_status(event, policy, build_now)
    assert status["temporal"] == "Excluded"
    assert status["is_public_eligible"] is False
    assert status["diagnostics"] or status["validation_errors"]
    assert _all_ids(_collections([event], build_now)) == []


@pytest.mark.parametrize(
    "publish_from",
    [
        "not-a-date",
        "2026-02-30",
        123,
        True,
        "2026-1-1",
        "2026-01-01T25:00:00+03:00",
        None,
        "",
    ],
)
def test_correction2_invalid_publish_from_blocks_all_collections(publish_from):
    policy = load_event_policy()
    build_now = datetime(2026, 12, 23, 12, 0, tzinfo=KAMPALA)
    event = _event(
        id="invalid-publish-from",
        date="2026-01-01",
        end_date="2026-01-01",
        historical_approved=True,
        publish_from=publish_from,
    )

    status = compute_event_status(event, policy, build_now)
    assert status["temporal"] == "Excluded"
    assert status["publish_from"] is None
    assert status["is_public_eligible"] is False
    assert any("publish_from" in item for item in status["diagnostics"])
    assert _all_ids(_collections([event], build_now)) == []


@pytest.mark.parametrize(
    "overrides",
    [
        {
            "publish_from": "2026-01-01",
            "publish_from_override": "2026-02-01",
        },
        {"publish_from_override": "2026-01-01"},
        {"publish_override": "2026-01-01"},
    ],
)
def test_correction2_conflicting_or_unauthorized_publish_override_blocks_all(
    overrides,
):
    policy = load_event_policy()
    build_now = datetime(2026, 12, 23, 12, 0, tzinfo=KAMPALA)
    event = _event(
        id="override-blocked",
        date="2026-01-01",
        end_date="2026-01-01",
        historical_approved=True,
        **overrides,
    )

    status = compute_event_status(event, policy, build_now)
    assert status["temporal"] == "Excluded"
    assert status["publish_from"] is None
    assert status["is_public_eligible"] is False
    assert any("publish_from" in item for item in status["diagnostics"])
    assert _all_ids(_collections([event], build_now)) == []


def test_correction2_future_publish_from_hides_started_and_ended_everywhere():
    policy = load_event_policy()
    ended = _event(
        id="ended-hidden",
        date="2026-10-25",
        end_date="2026-10-25",
        historical_approved=True,
        publish_from="2027-01-15T00:00:00+03:00",
    )
    ongoing = _event(
        id="ongoing-hidden",
        date="2026-12-28",
        end_date="2026-12-28",
        historical_approved=True,
        publish_from="2026-12-29T18:00:00+03:00",
    )
    build_now = datetime(2026, 12, 28, 18, 25, tzinfo=KAMPALA)

    statuses = {
        event["id"]: compute_event_status(event, policy, build_now)
        for event in (ended, ongoing)
    }
    assert statuses["ended-hidden"]["temporal"] == "Scheduled"
    assert statuses["ongoing-hidden"]["temporal"] == "Scheduled"
    for status in statuses.values():
        assert status["is_public_eligible"] is True
        assert status["is_visible_on_home"] is False
    assert _all_ids(_collections([ended, ongoing], build_now)) == []

    at_opening = datetime(2027, 1, 15, 0, 0, tzinfo=KAMPALA)
    collections = _collections([ended], at_opening)
    assert [event["id"] for event in collections["previous"]] == ["ended-hidden"]
    assert [event["id"] for event in collections["upcoming"]] == []


def test_correction2_historical_approval_required_for_previous_and_archive():
    policy = load_event_policy()
    build_now = datetime(2026, 12, 28, 18, 25, tzinfo=KAMPALA)

    unapproved_recent = _event(
        id="unapproved-recent",
        date="2026-10-25",
        end_date="2026-10-25",
    )
    unapproved_older = _event(
        id="unapproved-older",
        date="2026-08-01",
        end_date="2026-08-01",
    )
    withheld_recent = _event(
        id="withheld-recent",
        date="2026-10-25",
        end_date="2026-10-25",
        historical_approved=False,
    )
    invalid_flag = _event(
        id="invalid-historical",
        date="2026-10-25",
        end_date="2026-10-25",
        historical_approved="yes",
    )
    approved_recent = _event(
        id="approved-recent",
        date="2026-10-25",
        end_date="2026-10-25",
        historical_approved=True,
    )
    approved_older = _event(
        id="approved-older",
        date="2026-08-01",
        end_date="2026-08-01",
        historical_approved=True,
    )

    events = [
        unapproved_recent,
        unapproved_older,
        withheld_recent,
        invalid_flag,
        approved_recent,
        approved_older,
    ]
    collections = compute_event_collections(events, policy, build_now)
    assert [event["id"] for event in collections["previous"]] == [
        "approved-recent"
    ]
    assert [event["id"] for event in collections["archived"]] == [
        "approved-older"
    ]
    assert collections["upcoming"] == []
    assert collections["ongoing"] == []

    for event in (
        unapproved_recent,
        unapproved_older,
        withheld_recent,
        invalid_flag,
    ):
        status = compute_event_status(event, policy, build_now)
        assert status["temporal"] == "Excluded"
        assert status["is_public_eligible"] is False
        assert status["diagnostics"]

    assert any(
        HISTORICAL_APPROVAL_FIELD in item
        for item in compute_event_status(
            unapproved_recent,
            policy,
            build_now,
        )["diagnostics"]
    )

    policy_data = load_event_policy()
    assert policy_data["historical_approval_field"] == HISTORICAL_APPROVAL_FIELD


def test_correction2_build_reports_invalid_lifecycle_and_blocks_record(
    monkeypatch,
):
    monkeypatch.setenv("BUILD_NOW", "2026-12-28T18:25:00+03:00")
    monkeypatch.setattr(build, "warnings", [])
    data = build.load_all_data()
    target = next(
        event
        for event in data["events"]["events"]
        if event["id"] == HIS_TOUCH_ID
    )
    target["publish_from"] = "not-a-date"

    build.validate_all_data(data)
    lifecycle_warnings = [
        warning
        for warning in build.warnings
        if "publish_from" in warning
    ]
    assert lifecycle_warnings

    context = build.prepare_context(data)
    for key in (
        "events",
        "upcoming_events",
        "ongoing_events",
        "previous_events",
        "archived_events",
    ):
        assert all(event["id"] != HIS_TOUCH_ID for event in context[key])


def test_correction2_his_touch_renders_on_release_clock(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("BUILD_NOW", "2026-12-28T18:25:00+03:00")
    monkeypatch.setenv("SITE_BASE_URL", "https://divineriverchurch.org")
    monkeypatch.setattr(build, "warnings", [])

    data = build.load_all_data()
    build.validate_all_data(data)
    context = build.prepare_context(data)

    assert context["upcoming_events"] == []
    assert context["ongoing_events"] == []
    assert context["archived_events"] == []
    assert [event["id"] for event in context["previous_events"]] == [
        HIS_TOUCH_ID
    ]

    his_touch = context["previous_events"][0]
    assert his_touch["date"] == "2026-10-25"
    assert his_touch["display_date"] == "Sunday, 25 October 2026"
    assert his_touch["display_time"] == "3:00 PM"
    assert his_touch["historical_approved"] is True
    assert his_touch["event_status"]["temporal"] == "Previous"
    assert his_touch["event_status"]["publish_from"] == "2026-08-25"
    assert his_touch["media"]["poster"] == (
        "assets/images/events/2026-10-19 20.36.21.jpeg"
    )
    assert len(his_touch["media"]["gallery"]) == 6
    assert his_touch["external_links"]["tiktok"]["url"] == (
        "https://www.tiktok.com/@histouch3worship"
    )

    environment = build.create_environment()
    events_html = environment.get_template("events.html").render(**context)
    home_html = environment.get_template("index.html").render(**context)

    assert events_html.count(f'data-event-id="{HIS_TOUCH_ID}"') == 1
    assert f'id="event-details-{HIS_TOUCH_ID}"' in events_html
    assert "Previous Events" in events_html
    assert "No upcoming events are published right now." in events_html
    assert "Sunday, 25 October 2026" in events_html
    assert "3:00 PM" in events_html
    assert his_touch["media"]["poster"] in events_html
    for gallery_item in his_touch["media"]["gallery"]:
        assert gallery_item["image"] in events_html
    assert "https://www.tiktok.com/@histouch3worship" in events_html
    for fixture_token in ("test-event-", "test-fixture-", "events_2026"):
        assert fixture_token not in events_html

    assert HIS_TOUCH_ID not in home_html
    assert "Upcoming events will appear here when they are published." in home_html

    monkeypatch.setattr(build, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(build, "DIST_DIR", tmp_path / "dist")
    build.build()

    dist_events = (tmp_path / "dist" / "events" / "index.html").read_text(
        encoding="utf-8"
    )
    assert dist_events.count(f'data-event-id="{HIS_TOUCH_ID}"') == 1
    assert "Sunday, 25 October 2026" in dist_events

    for path in (tmp_path / "dist").rglob("*"):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for fixture_token in ("test-event-", "test-fixture-", "events_2026"):
            assert fixture_token not in text, path
