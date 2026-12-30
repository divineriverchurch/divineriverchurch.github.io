from __future__ import annotations

import copy
import json
import re
from datetime import date
from typing import Any, Mapping

from scripts.event_videos import EventVideoError, youtube_video_id

TARGET_TYPES = frozenset({"event", "programme", "recording"})
TARGET_PATHS = {
    "event": "src/data/events.json",
    "programme": "src/data/programmes.json",
    "recording": "src/data/event_videos.json",
}
TARGET_ID_FIELDS = {
    "event": "event_id",
    "programme": "programme_id",
    "recording": "recording_id",
}
_DAY_NAMES = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,79}$")


class CanonicalUpdateError(ValueError):
    pass


def normalize_target_type(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise CanonicalUpdateError("target_type must be text.")
    normalized = value.strip().lower().replace("-", "_")
    if not normalized or normalized in {"legacy", "public_update", "general"}:
        return None
    if normalized in {"events"}:
        return "event"
    if normalized in {"programmes", "programs", "program"}:
        return "programme"
    if normalized in {"recordings", "video", "videos", "event_video"}:
        return "recording"
    if normalized in TARGET_TYPES:
        return normalized
    raise CanonicalUpdateError("target_type must be event, programme, or recording.")


def canonical_target_id(draft: Mapping[str, Any], target_type: str) -> str:
    candidate = None
    for field in (
        TARGET_ID_FIELDS.get(target_type, ""),
        "target_id",
        "event_id",
    ):
        if field and isinstance(draft.get(field), str) and draft[field].strip():
            candidate = draft[field].strip()
            break
    if not candidate or not _ID_RE.fullmatch(candidate):
        raise CanonicalUpdateError("A valid canonical target identifier is required.")
    return candidate


def _decode_object(raw: bytes | str | None, path: str) -> dict[str, Any]:
    if isinstance(raw, bytes):
        text = raw.decode("utf-8")
    elif isinstance(raw, str):
        text = raw
    else:
        raise CanonicalUpdateError(f"Missing canonical source file {path}.")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CanonicalUpdateError(f"Canonical source file {path} is invalid JSON.") from exc
    if not isinstance(data, dict):
        raise CanonicalUpdateError(f"Canonical source file {path} must be a JSON object.")
    return data


def _encode_object(data: Mapping[str, Any]) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _details(draft: Mapping[str, Any]) -> dict[str, Any]:
    raw = draft.get("details")
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise CanonicalUpdateError("details must be an object.")
    return dict(raw)


def _clean_text(value: Any, field: str, maximum: int = 2000) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CanonicalUpdateError(f"{field} must be non-empty text.")
    text = value.strip()
    if len(text) > maximum:
        raise CanonicalUpdateError(f"{field} is too long.")
    return text


def _optional_text(value: Any, field: str, maximum: int = 4000) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise CanonicalUpdateError(f"{field} must be text.")
    text = value.strip()
    if len(text) > maximum:
        raise CanonicalUpdateError(f"{field} is too long.")
    return text or None


def _iso_date(value: Any, field: str = "date") -> str:
    text = _clean_text(value, field, maximum=30)
    try:
        date.fromisoformat(text)
    except ValueError as exc:
        raise CanonicalUpdateError(f"{field} must use YYYY-MM-DD.") from exc
    return text


def _clock_time(value: Any, field: str = "time") -> str:
    text = _clean_text(value, field, maximum=10)
    if not _TIME_RE.fullmatch(text):
        raise CanonicalUpdateError(f"{field} must use HH:MM.")
    return text


def _display_date(iso_date: str) -> str:
    parsed = date.fromisoformat(iso_date)
    return f"{parsed.strftime('%A')}, {parsed.day} {parsed.strftime('%B %Y')}"


def _format_clock(value: str) -> str:
    hour, minute = (int(part) for part in value.split(":", 1))
    suffix = "am" if hour < 12 else "pm"
    twelve = hour % 12 or 12
    if minute:
        return f"{twelve}:{minute:02d} {suffix}"
    return f"{twelve} {suffix}"


def _display_time(start: str, end: str) -> str:
    return f"{_format_clock(start)} to {_format_clock(end)}"


def _description(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        return [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    if isinstance(value, list):
        result: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise CanonicalUpdateError("description entries must be text.")
            if item.strip():
                result.append(item.strip())
        return result
    raise CanonicalUpdateError("description must be text or a list of text.")


def _validate_day(value: Any, field: str = "day") -> str:
    text = _clean_text(value, field, maximum=30)
    for name in _DAY_NAMES:
        if name.casefold() == text.casefold():
            return name
    if text.isdigit() and 0 <= int(text) <= 6:
        return _DAY_NAMES[int(text)]
    raise CanonicalUpdateError("day must be a weekday name such as Wednesday.")


def _update_event(data: dict[str, Any], draft: Mapping[str, Any], target_id: str) -> None:
    events = data.get("events")
    if not isinstance(events, list):
        raise CanonicalUpdateError("events.json must contain a top-level events list.")
    details = _details(draft)
    title = _clean_text(draft.get("title"), "title", maximum=200)
    event = next(
        (item for item in events if isinstance(item, dict) and item.get("id") == target_id),
        None,
    )
    if event is None:
        if "date" not in details:
            raise CanonicalUpdateError("A new canonical event requires a date.")
        fallback_event = next(
            (item for item in events if isinstance(item, dict) and isinstance(item.get("media"), Mapping)),
            None,
        )
        poster = None
        if fallback_event is not None:
            poster = fallback_event["media"].get("poster")
        if not isinstance(poster, str) or not poster:
            raise CanonicalUpdateError("A canonical poster reference is required for a new event.")
        iso_date = _iso_date(details.get("date"))
        start_time = _clock_time(details["start_time"], "start_time") if details.get("start_time") else "09:00"
        event = {
            "id": target_id,
            "title": title,
            "summary": _optional_text(details.get("summary"), "summary", maximum=500) or title,
            "description": _description(details.get("description")),
            "date": iso_date,
            "display_date": _optional_text(details.get("display_date"), "display_date", maximum=100) or _display_date(iso_date),
            "start_time": start_time,
            "display_time": _optional_text(details.get("display_time"), "display_time", maximum=100) or _format_clock(start_time).replace("am", "AM").replace("pm", "PM"),
            "venue": _optional_text(details.get("venue"), "venue", maximum=200) or "Divine River Church",
            "venue_short": _optional_text(details.get("venue_short"), "venue_short", maximum=120) or "At Church",
            "admission": _optional_text(details.get("admission"), "admission", maximum=200) or "Free",
            "featuring": [],
            "media": {
                "poster": poster,
                "poster_alt": title,
                "gallery": [],
            },
            "external_links": [],
            "use_site_youtube": False,
            "use_site_facebook": False,
            "use_site_directions": False,
            "published": True,
            "historical_approved": False,
            "sort_order": max((int(item.get("sort_order") or 0) for item in events if isinstance(item, dict)), default=0) + 1,
        }
        events.append(event)
        return

    event["title"] = title
    for field, maximum in (
        ("summary", 500),
        ("display_date", 100),
        ("display_time", 100),
        ("venue", 200),
        ("venue_short", 120),
        ("admission", 200),
    ):
        if field in details:
            value = _optional_text(details.get(field), field, maximum=maximum)
            if value is None:
                event.pop(field, None)
            else:
                event[field] = value
    if "description" in details:
        event["description"] = _description(details.get("description"))
    if "date" in details:
        iso_date = _iso_date(details.get("date"))
        event["date"] = iso_date
        if "display_date" not in details:
            event["display_date"] = _display_date(iso_date)
    if "start_time" in details:
        event["start_time"] = _clock_time(details.get("start_time"), "start_time")
    if "featuring" in details:
        featuring = details.get("featuring")
        if featuring is None:
            featuring = []
        if not isinstance(featuring, list) or not all(isinstance(item, str) for item in featuring):
            raise CanonicalUpdateError("featuring must be a list of text.")
        event["featuring"] = [item.strip() for item in featuring if item.strip()]
    if isinstance(details.get("published"), bool):
        event["published"] = details["published"]


def _update_programme(data: dict[str, Any], draft: Mapping[str, Any], target_id: str) -> None:
    programmes = data.get("programmes")
    if not isinstance(programmes, list):
        raise CanonicalUpdateError("programmes.json must contain a top-level programmes list.")
    details = _details(draft)
    name = _clean_text(draft.get("title"), "title", maximum=120)
    programme = next(
        (item for item in programmes if isinstance(item, dict) and item.get("id") == target_id),
        None,
    )
    if programme is None:
        if "day" not in details:
            raise CanonicalUpdateError("A new canonical programme requires a day.")
        if not details.get("display_time") and not (details.get("start_time") and details.get("end_time")):
            raise CanonicalUpdateError("A new canonical programme requires display_time or start and end times.")
        programme = {
            "id": target_id,
            "name": name,
            "description": _optional_text(details.get("description"), "description"),
            "day": _validate_day(details.get("day")),
            "start_time": _clock_time(details.get("start_time"), "start_time") if details.get("start_time") else None,
            "end_time": _clock_time(details.get("end_time"), "end_time") if details.get("end_time") else None,
            "display_time": None,
            "venue": _optional_text(details.get("venue"), "venue", maximum=200) or "At Church",
            "contact": _optional_text(details.get("contact"), "contact", maximum=200),
            "published": True,
            "sort_order": max((int(item.get("sort_order") or 0) for item in programmes if isinstance(item, dict)), default=0) + 1,
        }
        if details.get("display_time"):
            programme["display_time"] = _clean_text(details.get("display_time"), "display_time", maximum=100)
        else:
            programme["display_time"] = _display_time(programme["start_time"], programme["end_time"])
        programmes.append(programme)
        return

    programme["name"] = name
    if "description" in details:
        programme["description"] = _optional_text(details.get("description"), "description")
    if "day" in details:
        programme["day"] = _validate_day(details.get("day"))
    if "start_time" in details:
        programme["start_time"] = _clock_time(details.get("start_time"), "start_time") if details.get("start_time") else None
    if "end_time" in details:
        programme["end_time"] = _clock_time(details.get("end_time"), "end_time") if details.get("end_time") else None
    if "display_time" in details:
        programme["display_time"] = _optional_text(details.get("display_time"), "display_time", maximum=100)
    elif details.get("start_time") or details.get("end_time"):
        if programme.get("start_time") and programme.get("end_time"):
            programme["display_time"] = _display_time(programme["start_time"], programme["end_time"])
    elif not programme.get("display_time") and programme.get("start_time") and programme.get("end_time"):
        programme["display_time"] = _display_time(programme["start_time"], programme["end_time"])
    if "venue" in details:
        programme["venue"] = _optional_text(details.get("venue"), "venue", maximum=200) or "At Church"
    if "contact" in details:
        programme["contact"] = _optional_text(details.get("contact"), "contact", maximum=200)
    if isinstance(details.get("published"), bool):
        programme["published"] = details["published"]
    recurrence = programme.get("recurrence")
    if isinstance(recurrence, dict):
        if "day" in details:
            recurrence["weekday"] = programme["day"]
        if "start_time" in details and programme.get("start_time"):
            recurrence["start_time"] = programme["start_time"]
        if "end_time" in details and programme.get("end_time"):
            recurrence["end_time"] = programme["end_time"]


def _update_recording(data: dict[str, Any], draft: Mapping[str, Any], target_id: str, event_ids: set[str]) -> None:
    videos = data.get("videos")
    if not isinstance(videos, list):
        raise CanonicalUpdateError("event_videos.json must contain a top-level videos list.")
    if target_id not in event_ids:
        raise CanonicalUpdateError("A recording requires an existing canonical event.")
    links = draft.get("video_links") or []
    details = _details(draft)
    raw_url = details.get("url") or details.get("youtube_url") or (links[0] if links else None)
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise CanonicalUpdateError("A recording requires a YouTube URL.")
    url = raw_url.strip()
    try:
        video_id = youtube_video_id(url)
    except EventVideoError as exc:
        raise CanonicalUpdateError(str(exc)) from exc
    title = _clean_text(draft.get("title"), "title", maximum=200)
    existing = next(
        (
            item
            for item in videos
            if isinstance(item, dict)
            and item.get("event_id") == target_id
            and (item.get("video_id") == video_id or item.get("url") == url)
        ),
        None,
    )
    published = details.get("published")
    if not isinstance(published, bool):
        published = True
    if existing is None:
        record: dict[str, Any] = {
            "event_id": target_id,
            "title": title,
            "url": url,
            "video_id": video_id,
            "published": published,
        }
        published_at = _optional_text(details.get("published_at"), "published_at", maximum=60)
        if published_at:
            record["published_at"] = published_at
        thumbnail = _optional_text(details.get("thumbnail"), "thumbnail", maximum=500)
        if thumbnail:
            record["thumbnail"] = thumbnail
        videos.append(record)
    else:
        existing["title"] = title
        existing["url"] = url
        existing["video_id"] = video_id
        existing["published"] = published
        for field in ("published_at", "thumbnail"):
            if field in details:
                value = _optional_text(details.get(field), field, maximum=500)
                if value is None:
                    existing.pop(field, None)
                else:
                    existing[field] = value


def build_canonical_update(
    target_type: str,
    draft: Mapping[str, Any],
    source_files: Mapping[str, bytes | str],
) -> dict[str, bytes]:
    target = normalize_target_type(target_type)
    if target is None:
        raise CanonicalUpdateError("A canonical target type is required.")
    target_id = canonical_target_id(draft, target)
    path = TARGET_PATHS[target]
    data = copy.deepcopy(_decode_object(source_files.get(path), path))
    if target == "event":
        _update_event(data, draft, target_id)
    elif target == "programme":
        _update_programme(data, draft, target_id)
    else:
        events_data = _decode_object(source_files.get(TARGET_PATHS["event"]), TARGET_PATHS["event"])
        events = events_data.get("events")
        event_ids = {
            item.get("id")
            for item in events
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        } if isinstance(events, list) else set()
        if not event_ids:
            for item in data.get("videos", []):
                if isinstance(item, dict) and isinstance(item.get("event_id"), str):
                    event_ids.add(item["event_id"])
        _update_recording(data, draft, target_id, event_ids)
    return {path: _encode_object(data)}
