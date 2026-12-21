"""pytest tests for Stage 4 - Events UI and recordings (AT16-AT19, REG01-REG03)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build
from scripts.event_videos import (
    EventVideoError,
    published_videos_by_event,
    validate_event_videos,
    youtube_video_id,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
JS_PATH = PROJECT_ROOT / "src" / "assets" / "js" / "main.js"
CSS_PATH = PROJECT_ROOT / "src" / "assets" / "css" / "main.css"
RESPONSIVE_PATH = PROJECT_ROOT / "src" / "assets" / "css" / "responsive.css"
HIS_TOUCH_ID = "his-touch-worship-experience-2026"


def live_data():
    data = build.load_all_data()
    build.validate_all_data(data)
    return data


def render_events(data=None):
    if data is None:
        data = live_data()
    context = build.prepare_context(data)
    environment = build.create_environment()
    return environment.get_template("events.html").render(**context)


def test_AT16_renders_ongoing_upcoming_and_previous_collections():
    html = render_events()

    assert "Ongoing Events" not in html
    assert "Upcoming Events" in html
    assert "No upcoming events are published right now." in html
    assert "Previous Events" in html
    assert "event-card--previous" in html
    assert f'id="{HIS_TOUCH_ID}"' in html
    assert "Sunday, 25 October 2026" in html


def test_AT17_previous_carousel_and_collapsible_cards_are_accessible():
    html = render_events()

    assert html.count("data-event-carousel-prev") == 1
    assert html.count("data-event-carousel-next") == 1
    assert 'aria-controls="previous-events-track"' in html
    assert 'id="previous-events-track"' in html
    assert 'role="list"' in html
    assert 'role="listitem"' in html
    assert 'aria-expanded="false"' in html
    assert f'aria-controls="event-details-{HIS_TOUCH_ID}"' in html
    assert f'id="event-details-{HIS_TOUCH_ID}"' in html
    assert "Media Status" in html
    assert "Featured Guests" in html

    script = JS_PATH.read_text(encoding="utf-8")
    for token in (
        '"Escape"',
        '"Enter"',
        '" "',
        'aria-expanded',
        "data-event-close",
        "prefers-reduced-motion: reduce",
    ):
        assert token in script

    css = CSS_PATH.read_text(encoding="utf-8")
    responsive = RESPONSIVE_PATH.read_text(encoding="utf-8")
    assert "scroll-snap-type: x mandatory" in css
    assert "overflow-x: auto" in css
    assert "prefers-reduced-motion: reduce" in css
    assert "event-card.event-card--previous" in responsive


def test_AT18_published_recordings_validate_and_render_without_playlist_claim():
    video = {
        "event_id": HIS_TOUCH_ID,
        "video_id": "dQw4w9WgXcQ",
        "title": "His Touch Worship Experience 2026",
        "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "published": True,
    }
    data = live_data()
    data["event_videos"]["videos"].append(video)

    build.validate_all_data(data)
    html = render_events(data)

    assert video["title"] in html
    assert video["url"] in html
    assert "Watch on YouTube" in html
    assert "playlist" not in html.lower()

    valid = {"videos": [dict(video, published=False)]}
    validate_event_videos(valid, {HIS_TOUCH_ID})
    assert published_videos_by_event(valid) == {}


def test_AT18_recording_validation_rejects_bad_or_duplicate_records():
    base = {
        "event_id": HIS_TOUCH_ID,
        "video_id": "dQw4w9WgXcQ",
        "title": "Recording",
        "url": "https://youtu.be/dQw4w9WgXcQ",
        "published": True,
    }

    assert youtube_video_id(base["url"]) == "dQw4w9WgXcQ"

    with pytest.raises(EventVideoError):
        validate_event_videos(
            {"videos": [dict(base, event_id="missing-event")]},
            {HIS_TOUCH_ID},
        )

    with pytest.raises(EventVideoError):
        validate_event_videos(
            {"videos": [dict(base, url="https://example.com/watch?v=dQw4w9WgXcQ")]},
            {HIS_TOUCH_ID},
        )

    with pytest.raises(EventVideoError):
        validate_event_videos(
            {"videos": [dict(base, video_id="abcdefghijk")]},
            {HIS_TOUCH_ID},
        )

    with pytest.raises(EventVideoError):
        validate_event_videos(
            {"videos": [base, dict(base)]},
            {HIS_TOUCH_ID},
        )


def test_AT19_missing_poster_and_recordings_have_no_broken_output():
    data = live_data()
    data["event_videos"]["videos"] = []
    context = build.prepare_context(data)

    for event in context["previous_events"]:
        event.pop("media", None)
    for event in context["events"]:
        event.pop("media", None)

    environment = build.create_environment()
    html = environment.get_template("events.html").render(**context)

    assert 'class="event-card__image"' not in html
    assert "event-card__video-link" not in html
    assert "event-card__video-thumbnail" not in html
    assert "No event poster has been published." in html


def test_WP2_archive_disclosure_is_collapsed_and_omits_blank_fields():
    context = build.prepare_context(live_data())
    archived_event = dict(context["previous_events"][0])
    archived_event.update(
        {
            "id": "archive-test-001",
            "date": "2026-08-01",
            "end_date": "2026-08-01",
            "archive_year": "2026",
            "display_date": "Saturday, 1 August 2026",
            "display_end_date": "Saturday, 1 August 2026",
            "summary": None,
            "description": None,
            "venue": None,
            "venue_short": None,
            "admission": None,
            "featuring": None,
            "day_label": None,
            "next_session_label": None,
            "display_time": None,
            "videos": [],
        }
    )
    context["archived_events"] = [archived_event]

    environment = build.create_environment()
    html = environment.get_template("events.html").render(**context)

    details_tag = re.search(r'<details class="events-archive"[^>]*>', html)
    assert details_tag is not None
    assert "open" not in details_tag.group(0)

    assert "View Earlier Events (Archive)" in html
    assert re.search(r"1\s+event", html)
    assert 'id="archive-test-001"' in html
    assert 'id="archive-year-2026"' in html

    archive_html = html[html.index('<details class="events-archive"'):]
    assert "event-card--previous" in archive_html
    assert "event-card__description" not in archive_html
    assert "event-card__venue-short" not in archive_html
    assert "event-card__admission" not in archive_html
    assert "Details to follow" not in archive_html


def test_WP2_archive_heading_absent_when_no_archived_events():
    context = build.prepare_context(live_data())
    context["archived_events"] = []

    environment = build.create_environment()
    html = environment.get_template("events.html").render(**context)

    assert "events-archive" not in html


def test_REG01_event_collections_remain_unique_and_source_year_excluded():
    data = live_data()
    collections = build.compute_event_collections(
        data["events"]["events"],
        build.load_event_policy(),
        build._resolve_build_now(),
    )

    all_events = (
        collections["ongoing"]
        + collections["upcoming"]
        + collections["previous"]
        + collections["archived"]
    )
    ids = [event["id"] for event in all_events]

    assert len(ids) == len(set(ids))
    assert all(event.get("source_year") != 2026 for event in all_events)


def test_REG02_prepare_context_preserves_programmes_and_event_context():
    context = build.prepare_context(live_data())

    for key in (
        "programmes",
        "programme_day_order",
        "programme_overlaps",
        "events",
        "ongoing_events",
        "upcoming_events",
        "previous_events",
        "archived_events",
        "event_policy",
        "build_now",
    ):
        assert key in context

    assert context["events"]
    assert context["previous_events"]
    assert all("videos" in event for event in context["events"])


def test_REG03_existing_event_and_programme_constraints_still_hold():
    data = live_data()
    events = data["events"]["events"]
    his_touch = next(event for event in events if event["id"] == HIS_TOUCH_ID)

    assert his_touch["published"] is True
    assert his_touch["media"]["poster"]
    assert len(his_touch["media"]["gallery"]) == 6
    assert data["event_videos"]["videos"] == []

    context = build.prepare_context(data)
    assert len(context["previous_events"]) == 1
    assert context["previous_events"][0]["id"] == HIS_TOUCH_ID
