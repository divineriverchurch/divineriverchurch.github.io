"""pytest tests for Stage 3 - Overnight Recurrence & Multi-Day Progress."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build
from scripts.event_lifecycle import compute_event_collections, compute_event_status
from scripts.event_sessions import (
    SessionError,
    compute_session_progress,
    validate_event_sessions,
    validate_sessions,
)
from scripts.programmes_recurrence import (
    describe_recurrence,
    detect_schedule_overlaps,
    generate_occurrences,
    get_programme_visibility,
    next_occurrences,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROGRAMMES_PATH = PROJECT_ROOT / "src" / "data" / "programmes.json"


def load_programmes():
    with PROGRAMMES_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)["programmes"]


def programme_by_id(programme_id):
    for programme in load_programmes():
        if programme["id"] == programme_id:
            return programme
    raise AssertionError(f"Missing programme {programme_id}")


def multi_night_event():
    return {
        "id": "three-night-prayer",
        "title": "Three Night Prayer",
        "summary": "Three overnight sessions",
        "date": "2027-07-09",
        "end_date": "2027-07-12",
        "start_time": "20:00",
        "published": True,
        "historical_approved": True,
        "editorial": "approved",
        "admin_state": "scheduled",
        "sessions": [
            {
                "session_id": "night-1",
                "programme_day_id": "day-1",
                "start_at": "2027-07-09T20:00:00+03:00",
                "end_at": "2027-07-10T04:00:00+03:00",
            },
            {
                "session_id": "night-2",
                "programme_day_id": "day-2",
                "start_at": "2027-07-10T20:00:00+03:00",
                "end_at": "2027-07-11T04:00:00+03:00",
            },
            {
                "session_id": "night-3",
                "programme_day_id": "day-3",
                "start_at": "2027-07-11T20:00:00+03:00",
                "end_at": "2027-07-12T04:00:00+03:00",
            },
        ],
    }


def test_AT09_multi_day_progress_stays_ongoing_between_sessions():
    event = multi_night_event()
    policy = build.load_event_policy()

    expected = [
        ("2027-07-09T21:00:00+03:00", "Day 1 of 3", "in_session"),
        ("2027-07-10T12:00:00+03:00", "Day 2 of 3", "between"),
        ("2027-07-10T21:00:00+03:00", "Day 2 of 3", "in_session"),
        ("2027-07-11T12:00:00+03:00", "Day 3 of 3", "between"),
        ("2027-07-11T21:00:00+03:00", "Day 3 of 3", "in_session"),
    ]
    for now, label, state in expected:
        progress = compute_session_progress(event, now)
        status = compute_event_status(event, policy, now)
        assert progress["total_days"] == 3
        assert progress["day_label"] == label
        assert progress["state"] == state
        assert status["temporal"] == "Ongoing"
        assert status["day_label"] == label
        if state == "between":
            assert status["next_session_label"].startswith("Next session:")
        else:
            assert progress["day_label"] == label

    after_last = "2027-07-12T05:00:00+03:00"
    assert compute_event_status(event, policy, after_last)["temporal"] == "Previous"
    assert compute_session_progress(event, after_last)["state"] == "after"

    collections = compute_event_collections(
        [event],
        policy,
        "2027-07-10T12:00:00+03:00",
    )
    assert len(collections["ongoing"]) == 1
    assert collections["ongoing"][0]["day_label"] == "Day 2 of 3"
    assert collections["ongoing"][0]["next_session_label"].startswith(
        "Next session:"
    )


def test_AT09_single_day_groups_sessions_and_omits_progress_without_schedule():
    event = {
        "id": "single-day",
        "title": "Single Day",
        "summary": "Two sessions on one programme day",
        "date": "2027-08-06",
        "end_date": "2027-08-06",
        "start_time": "09:00",
        "published": True,
        "editorial": "approved",
        "admin_state": "scheduled",
        "sessions": [
            {
                "session_id": "morning",
                "programme_day_id": "day-1",
                "start_at": "2027-08-06T09:00:00+03:00",
                "end_at": "2027-08-06T12:00:00+03:00",
            },
            {
                "session_id": "afternoon",
                "programme_day_id": "day-1",
                "start_at": "2027-08-06T14:00:00+03:00",
                "end_at": "2027-08-06T17:00:00+03:00",
            },
        ],
    }
    progress = compute_session_progress(event, "2027-08-06T15:00:00+03:00")
    assert progress["total_days"] == 1
    assert progress["current_day"] == 1
    assert progress["day_label"] == "Day 1 of 1"
    assert progress["state"] == "in_session"

    no_sessions = {
        "id": "plain-event",
        "title": "Plain Event",
        "summary": "No session schedule",
        "date": "2027-08-05",
        "end_date": "2027-08-07",
        "start_time": "09:00",
        "published": True,
        "editorial": "approved",
        "admin_state": "scheduled",
    }
    policy = build.load_event_policy()
    status = compute_event_status(
        no_sessions,
        policy,
        "2027-08-06T10:00:00+03:00",
    )
    assert status["temporal"] == "Ongoing"
    assert status["day_label"] is None
    assert status["next_session_label"] is None
    assert status["session_progress"] is None
    assert compute_session_progress(no_sessions, "2027-08-06T10:00:00+03:00")[
        "day_label"
    ] is None


def test_AT09_session_validation_rejects_bad_schedules():
    valid = multi_night_event()["sessions"]
    validate_sessions(valid)

    bad_end = [dict(valid[0], end_at="2027-07-09T19:00:00+03:00")]
    with pytest.raises(SessionError):
        validate_sessions(bad_end)

    naive = [
        dict(valid[0], start_at="2027-07-09T20:00:00", end_at="2027-07-10T04:00:00")
    ]
    with pytest.raises(SessionError):
        validate_sessions(naive)

    missing_day = [dict(valid[0], programme_day_id="")]
    with pytest.raises(SessionError):
        validate_sessions(missing_day)

    duplicate_id = [valid[0], dict(valid[1], session_id=valid[0]["session_id"])]
    with pytest.raises(SessionError):
        validate_sessions(duplicate_id)

    overlapping = [
        valid[0],
        dict(
            valid[1],
            start_at="2027-07-10T03:00:00+03:00",
            end_at="2027-07-10T05:00:00+03:00",
        ),
    ]
    with pytest.raises(SessionError):
        validate_sessions(overlapping)

    with pytest.raises(SessionError):
        validate_event_sessions({"sessions": bad_end})


def test_AT13_weekly_wednesday_overnight_crosses_year_boundary():
    programme = programme_by_id("wednesday-overnight-prayers")
    occurrences = generate_occurrences(programme, date(2026, 12, 29), count=3)
    assert [item["start_date"].isoformat() for item in occurrences] == [
        "2026-12-30",
        "2027-01-06",
        "2027-01-13",
    ]
    assert [item["end_date"].isoformat() for item in occurrences] == [
        "2026-12-31",
        "2027-01-07",
        "2027-01-14",
    ]
    for item in occurrences:
        assert item["start_at"].isoformat() == (
            f"{item['start_date'].isoformat()}T20:00:00+03:00"
        )
        assert item["end_at"].isoformat() == (
            f"{item['end_date'].isoformat()}T04:00:00+03:00"
        )

    after_end = next_occurrences(
        programme,
        "2026-12-31T04:00:00+03:00",
        count=1,
    )
    assert after_end[0]["start_date"].isoformat() == "2027-01-06"
    during = next_occurrences(
        programme,
        "2026-12-30T21:00:00+03:00",
        count=1,
    )
    assert during[0]["start_date"].isoformat() == "2026-12-30"


def test_AT13_weekly_exception_cancels_or_overrides_occurrence():
    programme = programme_by_id("wednesday-overnight-prayers")
    cancelled = dict(
        programme,
        exceptions=[{"date": "2027-01-06", "cancelled": True}],
    )
    dates = [
        item["start_date"].isoformat()
        for item in generate_occurrences(cancelled, date(2026, 12, 29), count=2)
    ]
    assert dates == ["2026-12-30", "2027-01-13"]

    moved = dict(
        programme,
        exceptions=[
            {
                "date": "2027-01-06",
                "start_time": "21:00",
                "end_time": "05:00",
            }
        ],
    )
    occurrence = generate_occurrences(moved, date(2027, 1, 6), count=1)[0]
    assert occurrence["start_at_iso"] == "2027-01-06T21:00:00+03:00"
    assert occurrence["end_at_iso"] == "2027-01-07T05:00:00+03:00"
    assert occurrence["exception_applied"] is True


def test_AT14_monthly_last_friday_handles_all_month_lengths():
    programme = programme_by_id("last-friday-overnight-prayers")
    dates_2027 = [
        item["start_date"].isoformat()
        for item in generate_occurrences(programme, date(2027, 1, 1), count=4)
    ]
    assert dates_2027 == ["2027-01-29", "2027-02-26", "2027-03-26", "2027-04-30"]

    dates_2028 = [
        item["start_date"].isoformat()
        for item in generate_occurrences(programme, date(2028, 1, 1), count=3)
    ]
    assert dates_2028 == ["2028-01-28", "2028-02-25", "2028-03-31"]

    occurrences = generate_occurrences(programme, date(2027, 1, 1), count=4)
    for item in occurrences:
        assert item["start_at"].strftime("%H:%M") == "20:00"
        assert item["end_at"].strftime("%H:%M") == "04:00"
        assert item["end_at"] > item["start_at"]
        assert item["start_at"].strftime("%A") == "Friday"
        assert item["end_at"].strftime("%A") == "Saturday"

    after_january = next_occurrences(
        programme,
        "2027-01-30T04:00:00+03:00",
        count=1,
    )
    assert after_january[0]["start_date"].isoformat() == "2027-02-26"

    cancelled_feb = dict(
        programme,
        exceptions=[{"date": "2027-02-26", "cancelled": True}],
    )
    dates = [
        item["start_date"].isoformat()
        for item in generate_occurrences(cancelled_feb, date(2027, 1, 1), count=3)
    ]
    assert dates == ["2027-01-29", "2027-03-26", "2027-04-30"]


def test_AT15_inactive_programmes_absent_and_dec05_overlap_preserved():
    programmes = load_programmes()
    programme_ids = {item["id"] for item in programmes}
    assert {
        "womens-fellowship",
        "intercession",
        "mid-week-services",
        "bible-study",
        "wednesday-overnight-prayers",
        "last-friday-overnight-prayers",
    } <= programme_ids

    inactive_ids = {
        "thursday-choir",
        "thursday-choir-practice",
        "saturday-church-cleaning",
        "church-cleaning",
        "saturday-choir",
        "saturday-choir-practice",
    }
    assert not (programme_ids & inactive_ids)
    for programme in programmes:
        name = programme.get("name", "").lower()
        assert "thursday choir" not in name
        assert "saturday" not in name

    overlaps = detect_schedule_overlaps(programmes)
    dec_05 = [item for item in overlaps if item["code"] == "DEC-05"]
    assert len(dec_05) == 1
    assert dec_05[0]["overlap_start"] == "20:00"
    assert dec_05[0]["overlap_end"] == "21:00"

    midweek = programme_by_id("mid-week-services")
    overnight = programme_by_id("wednesday-overnight-prayers")
    assert (midweek["start_time"], midweek["end_time"]) == ("18:00", "21:00")
    assert (overnight["start_time"], overnight["end_time"]) == ("20:00", "04:00")

    data = build.load_all_data()
    build.validate_all_data(data)
    context = build.prepare_context(data)
    context_ids = {item["id"] for item in context["programmes"]}
    assert context_ids == {
        "womens-fellowship",
        "intercession",
        "mid-week-services",
        "bible-study",
        "wednesday-overnight-prayers",
        "last-friday-overnight-prayers",
    }
    assert context["programme_day_order"] == [
        "Monday",
        "Tuesday",
        "Wednesday",
        "Friday",
    ]
    assert "Thursday" not in context["programme_day_order"]
    assert "Saturday" not in context["programme_day_order"]
    assert context["programme_overlaps"][0]["code"] == "DEC-05"
    for programme in context["programmes"]:
        if programme.get("recurrence"):
            assert programme["recurrence_description"]
            assert len(programme["next_occurrences"]) == 3


def _visible_at(programme_id, timestamp):
    metadata = get_programme_visibility(
        programme_by_id(programme_id),
        timestamp,
    )
    return metadata["is_visible_today"]


def test_WP3_overnight_prayers_follow_kampala_midnight_window():
    assert _visible_at(
        "wednesday-overnight-prayers",
        "2026-12-21T12:00:00+03:00",
    ) is False
    assert _visible_at(
        "wednesday-overnight-prayers",
        "2026-12-22T23:59:59+03:00",
    ) is False
    assert _visible_at(
        "wednesday-overnight-prayers",
        "2026-12-23T00:00:00+03:00",
    ) is True
    assert _visible_at(
        "wednesday-overnight-prayers",
        "2026-12-23T23:59:59+03:00",
    ) is True
    assert _visible_at(
        "wednesday-overnight-prayers",
        "2026-12-24T00:00:00+03:00",
    ) is False


def test_WP3_last_friday_only_visible_on_last_friday():
    assert _visible_at(
        "last-friday-overnight-prayers",
        "2026-12-18T12:00:00+03:00",
    ) is False
    assert _visible_at(
        "last-friday-overnight-prayers",
        "2026-12-25T00:00:00+03:00",
    ) is True
    assert _visible_at(
        "last-friday-overnight-prayers",
        "2026-12-25T23:59:59+03:00",
    ) is True
    assert _visible_at(
        "last-friday-overnight-prayers",
        "2026-12-26T00:00:00+03:00",
    ) is False


def test_WP3_exception_date_suppresses_visibility():
    programme = dict(
        programme_by_id("wednesday-overnight-prayers"),
        exceptions=[{"date": "2026-12-23"}],
    )
    metadata = get_programme_visibility(
        programme,
        "2026-12-23T12:00:00+03:00",
    )
    assert metadata["is_visible_today"] is False


def test_WP3_regular_programmes_are_not_gated():
    for programme_id in (
        "womens-fellowship",
        "intercession",
        "mid-week-services",
        "bible-study",
    ):
        assert get_programme_visibility(
            programme_by_id(programme_id),
            "2026-12-23T12:00:00+03:00",
        ) is None


def _programme_article_tag(html, programme_id):
    match = re.search(
        r"<article[^>]*data-programme-id=\""
        + re.escape(programme_id)
        + r"\"[^>]*>",
        html,
        re.S,
    )
    assert match is not None
    return match.group(0)


def test_WP3_rendered_cards_reflect_build_time_visibility(monkeypatch):
    monkeypatch.setenv("BUILD_NOW", "2026-12-22T12:00:00+03:00")
    data = build.load_all_data()
    build.validate_all_data(data)
    context = build.prepare_context(data)
    html = build.create_environment().get_template(
        "programmes.html"
    ).render(**context)

    assert html.count("data-programme-visibility") == 2
    assert "hidden" in _programme_article_tag(
        html, "wednesday-overnight-prayers"
    )
    assert "hidden" in _programme_article_tag(
        html, "last-friday-overnight-prayers"
    )

    monkeypatch.setenv("BUILD_NOW", "2026-12-23T12:00:00+03:00")
    context = build.prepare_context(data)
    html = build.create_environment().get_template(
        "programmes.html"
    ).render(**context)

    assert "hidden" not in _programme_article_tag(
        html, "wednesday-overnight-prayers"
    )
    assert "hidden" in _programme_article_tag(
        html, "last-friday-overnight-prayers"
    )


def test_WP3_node_visibility_helper_matches_kampala_boundaries():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not available")

    script = """
const assert = require("node:assert/strict");
const visibility = require(process.argv[1]);

const weekly = {
    recurrenceKind: "weekly",
    targetWeekdayIndex: 3,
    timeZone: "Africa/Kampala",
    visibleFrom: "00:00",
    visibleUntilNextDay: "00:00",
    exceptions: []
};
const monthly = {
    recurrenceKind: "monthly_last_weekday",
    targetWeekdayIndex: 5,
    timeZone: "Africa/Kampala",
    visibleFrom: "00:00",
    visibleUntilNextDay: "00:00",
    exceptions: []
};
const visible = (iso, config) => visibility.isProgrammeVisible(
    new Date(iso),
    config
);

assert.equal(visible("2026-12-21T12:00:00+03:00", weekly), false);
assert.equal(visible("2026-12-22T23:59:59+03:00", weekly), false);
assert.equal(visible("2026-12-23T00:00:00+03:00", weekly), true);
assert.equal(visible("2026-12-23T23:59:59+03:00", weekly), true);
assert.equal(visible("2026-12-24T00:00:00+03:00", weekly), false);
assert.equal(visible("2026-12-18T12:00:00+03:00", monthly), false);
assert.equal(visible("2026-12-25T00:00:00+03:00", monthly), true);
assert.equal(visible("2026-12-26T00:00:00+03:00", monthly), false);
assert.equal(
    visible(
        "2026-12-23T12:00:00+03:00",
        Object.assign({}, weekly, { exceptions: ["2026-12-23"] })
    ),
    false
);
assert.equal(
    visibility.millisecondsUntilNextMidnight(
        new Date("2026-12-23T23:59:59+03:00")
    ),
    1000
);
"""

    subprocess.run(
        [node, "-e", script, str(PROJECT_ROOT / "src/assets/js/main.js")],
        check=True,
        capture_output=True,
        text=True,
    )



def test_WP7_programme_descriptions_omit_timezone_label():
    for programme_id in (
        "wednesday-overnight-prayers",
        "last-friday-overnight-prayers",
    ):
        description = describe_recurrence(programme_by_id(programme_id))
        assert "Africa/Kampala" not in description
        assert "EAT" not in description
