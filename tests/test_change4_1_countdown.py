"""Change 4.1 C3 Coming Up Next countdown payload, card and JS tests."""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build

PROJECT_ROOT = Path(__file__).resolve().parents[1]
JS_PATH = PROJECT_ROOT / "src" / "assets" / "js" / "main.js"


def _published_event(**overrides):
    event = {
        "id": "c3-prayer-night",
        "title": "C3 Prayer Night",
        "date": "2027-03-04",
        "end_date": "2027-03-04",
        "published": True,
        "editorial": "approved",
        "admin_state": "scheduled",
        "use_site_directions": True,
        "countdown_enabled": True,
    }
    event.update(overrides)
    return event


def _payload(upcoming=None, ongoing=None):
    data = build.load_all_data()
    site_data = data["site"]
    return build.build_countdown_payload(
        site_data,
        site_data.get("service_times", []),
        data["programmes"].get("programmes", []),
        upcoming or [],
        ongoing or [],
    )


def test_c3_countdown_enabled_validation_is_boolean_and_default_false():
    data = build.load_all_data()
    events_data = copy.deepcopy(data["events"])
    events_data["events"][0]["countdown_enabled"] = True
    build.validate_events(events_data)

    events_data["events"][0]["countdown_enabled"] = False
    build.validate_events(events_data)

    events_data["events"][0].pop("countdown_enabled", None)
    build.validate_events(events_data)

    for invalid in ("true", "yes", 1, 0, [], {}):
        bad = copy.deepcopy(data["events"])
        bad["events"][0]["countdown_enabled"] = invalid
        with pytest.raises(
            build.BuildValidationError,
            match="countdown_enabled must be a boolean",
        ):
            build.validate_events(bad)

    unapproved = {"events": [{"id": "x", "countdown_enabled": "yes"}]}
    with pytest.raises(build.BuildValidationError, match="boolean"):
        build.validate_events(unapproved)


def test_c3_payload_contains_only_approved_gatherings_and_safe_fields():
    payload = _payload(
        upcoming=[
            _published_event(
                email="private@example.invalid",
                private_notes="PRIVATE_NOTE_C3",
                venue="Main Hall",
                venue_short="Main Hall",
            ),
            _published_event(
                id="disabled-event",
                title="Disabled Event",
                countdown_enabled=False,
            ),
            _published_event(
                id="draft-event",
                title="Draft Event",
                published=False,
            ),
        ]
    )
    assert payload["timezone"] == "Africa/Kampala"
    assert payload["programmesUrl"] == "/programmes/"
    assert payload["directionsUrl"].startswith("https://")
    ids = [item["id"] for item in payload["gatherings"]]
    assert "mid-week-services" not in ids
    assert "disabled-event" not in ids
    assert "draft-event" not in ids
    assert ids == [
        "sunday-first-service",
        "sunday-second-service",
        "wednesday-overnight-prayers",
        "last-friday-overnight-prayers",
        "c3-prayer-night",
    ]

    service = payload["gatherings"][0]
    assert service["name"] == "Sunday First Service"
    assert service["venue"] == "At Church"
    assert service["recurrence"]["weekday"] == "Sunday"
    assert service["recurrence"]["startTime"] == "08:00"
    assert service["recurrence"]["endTime"] == "10:00"
    assert service["recurrence"]["endDayOffset"] == 0
    assert service["directionsUrl"].startswith("https://")

    overnight = next(
        item
        for item in payload["gatherings"]
        if item["id"] == "wednesday-overnight-prayers"
    )
    assert overnight["recurrence"]["endDayOffset"] == 1
    assert overnight["exceptions"] == []

    event = next(
        item
        for item in payload["gatherings"]
        if item["id"] == "c3-prayer-night"
    )
    assert event["kind"] == "event"
    assert event["url"] == "/events/#c3-prayer-night"
    assert event["startDate"] == "2027-03-04"
    assert event["startTime"] is None
    assert event["endTime"] is None
    assert event["hasConfirmedTime"] is False
    assert event["directionsUrl"] == payload["directionsUrl"]
    serialized = json.dumps(payload)
    assert "PRIVATE_NOTE_C3" not in serialized
    assert "private@example.invalid" not in serialized

    no_directions = _payload(
        upcoming=[
            _published_event(
                id="no-directions",
                use_site_directions=False,
                start_time="15:00",
                end_time="17:00",
            )
        ]
    )
    item = next(
        entry
        for entry in no_directions["gatherings"]
        if entry["id"] == "no-directions"
    )
    assert item["directionsUrl"] is None
    assert item["startTime"] == "15:00"
    assert item["hasConfirmedTime"] is True

    unsafe = build.build_countdown_payload(
        {
            "location": {
                "directions_url": "javascript:alert(1)",
                "google_maps_url": "data:text/html,bad",
            }
        },
        [],
        [],
        [],
        [],
    )
    assert unsafe["directionsUrl"] is None


def test_c3_payload_normalizes_sessions_and_keeps_event_order():
    payload = _payload(
        upcoming=[
            _published_event(
                id="conference",
                title="Church Conference",
                date="2027-07-09",
                end_date="2027-07-11",
                sessions=[
                    {
                        "session_id": "night-2",
                        "programme_day_id": "day-2",
                        "start_at": "2027-07-10T20:00:00+03:00",
                        "end_at": "2027-07-11T04:00:00+03:00",
                    },
                    {
                        "session_id": "night-1",
                        "programme_day_id": "day-1",
                        "start_at": "2027-07-09T20:00:00+03:00",
                        "end_at": "2027-07-10T04:00:00+03:00",
                    },
                ],
            )
        ]
    )
    event = next(
        item
        for item in payload["gatherings"]
        if item["id"] == "conference"
    )
    sessions = event["sessions"]
    assert [session["sessionId"] for session in sessions] == [
        "night-1",
        "night-2",
    ]
    assert sessions[0]["dayLabel"] == "Day 1 of 2"
    assert sessions[1]["dayLabel"] == "Day 2 of 2"
    assert "Friday, 09 July 2027" in sessions[0]["label"]
    assert sessions[0]["startAt"] == "2027-07-09T20:00:00+03:00"


def test_c3_rendered_homepage_has_single_card_after_services_and_before_sermons():
    data = build.load_all_data()
    context = build.prepare_context(data)
    environment = build.create_environment()
    html = environment.get_template("index.html").render(**context)

    assert html.count("data-coming-up-next") == 1
    assert html.count('id="coming-up-next-data"') == 1
    assert html.count("COMING UP NEXT") == 1
    assert "See our church programmes for upcoming gatherings" in html
    assert 'aria-live="assertive"' not in html

    services_position = html.index("Mid-Week &amp; Overnight Prayers")
    countdown_position = html.index("data-coming-up-next")
    sermons_position = html.index("Sermons + Live")
    assert services_position < countdown_position < sermons_position

    match = re.search(
        r'<script[^>]*id="coming-up-next-data"[^>]*>(.*?)</script>',
        html,
        re.S,
    )
    assert match
    embedded = json.loads(match.group(1))
    assert embedded == context["coming_up_next"]
    assert embedded["timezone"] == "Africa/Kampala"

    assert "Worship With Us" in html
    assert "Sunday Services" in html
    assert "Get Directions" in html


def test_c3_node_integration_uses_built_payload_without_skip():
    node = shutil.which("node")
    assert node, "Node.js is required for C3 verification"
    payload = _payload()
    script = """
const fs = require("node:fs");
const countdown = require(process.argv[1]);
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const next = countdown.getComingUpNext(
    payload,
    new Date("2027-03-07T04:00:00Z")
);
if (!next || next.id !== "sunday-first-service") {
    throw new Error("Expected Sunday First Service");
}
if (next.countdownLabel !== "Starts in 1 hour") {
    throw new Error(`Unexpected label: ${next.countdownLabel}`);
}
if (next.scheduleLabel !== "Sunday at 8:00 am") {
    throw new Error(`Unexpected schedule: ${next.scheduleLabel}`);
}
if (countdown.getComingUpNext({ gatherings: [] }, new Date()) !== null) {
    throw new Error("Expected empty payload fallback");
}
console.log("C3 node integration passed");
"""
    result = subprocess.run(
        [node, "-e", script, str(JS_PATH)],
        input=json.dumps(payload),
        check=True,
        capture_output=True,
        text=True,
    )
    assert "C3 node integration passed" in result.stdout
