from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlparse

YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "www.youtu.be",
}

VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")


class EventVideoError(ValueError):
    pass


def _require_string(
    record: dict[str, Any],
    field: str,
    description: str,
) -> str:
    value = record.get(field)

    if not isinstance(value, str) or not value.strip():
        raise EventVideoError(
            f"{description} requires a non-empty '{field}' value."
        )

    return value.strip()


def youtube_video_id(url: str) -> str:
    parsed = urlparse(url)

    if parsed.scheme not in ("http", "https"):
        raise EventVideoError(
            "YouTube recording URL must use http or https."
        )

    host = (parsed.hostname or "").lower()

    if host not in YOUTUBE_HOSTS:
        raise EventVideoError(
            f"YouTube recording URL uses an unsupported host: {host}."
        )

    if host in ("youtu.be", "www.youtu.be"):
        candidate = parsed.path.strip("/").split("/")[0]
    elif parsed.path == "/watch":
        candidate = parse_qs(parsed.query).get("v", [""])[0]
    elif parsed.path.startswith("/embed/"):
        candidate = parsed.path.split("/embed/", 1)[1].split("/")[0]
    elif parsed.path.startswith("/shorts/"):
        candidate = parsed.path.split("/shorts/", 1)[1].split("/")[0]
    else:
        candidate = ""

    if not VIDEO_ID_PATTERN.fullmatch(candidate):
        raise EventVideoError(
            "YouTube recording URL does not contain a valid video ID."
        )

    return candidate


def validate_event_videos(
    data: dict[str, Any],
    event_ids: set[str],
) -> None:
    videos = data.get("videos")

    if not isinstance(videos, list):
        raise EventVideoError(
            "event_videos.json must contain a top-level 'videos' list."
        )

    seen: set[tuple[str, str]] = set()

    for index, record in enumerate(videos, start=1):
        if not isinstance(record, dict):
            raise EventVideoError(
                f"event_videos.json video {index} must be an object."
            )

        description = f"Event video {index}"
        event_id = _require_string(record, "event_id", description)
        title = _require_string(record, "title", description)
        url = _require_string(record, "url", description)

        if event_id not in event_ids:
            raise EventVideoError(
                f"{description} references unknown event '{event_id}'."
            )

        video_id = _require_string(record, "video_id", description)

        if not VIDEO_ID_PATTERN.fullmatch(video_id):
            raise EventVideoError(
                f"{description} has an invalid video_id '{video_id}'."
            )

        if youtube_video_id(url) != video_id:
            raise EventVideoError(
                f"{description} video_id does not match its YouTube URL."
            )

        if record.get("published") not in (True, False):
            raise EventVideoError(
                f"{description} requires published to be true or false."
            )

        thumbnail = record.get("thumbnail")

        if thumbnail is not None and (
            not isinstance(thumbnail, str) or not thumbnail.strip()
        ):
            raise EventVideoError(
                f"{description} thumbnail must be a non-empty string."
            )

        published = record.get("published_at")

        if published is not None and (
            not isinstance(published, str) or not published.strip()
        ):
            raise EventVideoError(
                f"{description} published_at must be a non-empty string."
            )

        key = (event_id, video_id)

        if key in seen:
            raise EventVideoError(
                f"Duplicate recording '{video_id}' for event '{event_id}'."
            )

        seen.add(key)

        if not title:
            raise EventVideoError(
                f"{description} requires a title."
            )
def published_videos_by_event(
    data: dict[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}

    for record in data.get("videos", []):
        if not isinstance(record, dict) or record.get("published") is not True:
            continue

        grouped.setdefault(record["event_id"], []).append(dict(record))

    for videos in grouped.values():
        videos.sort(
            key=lambda item: (
                item.get("published")
                or "",
                item.get("title", ""),
            ),
            reverse=True,
        )

    return grouped
