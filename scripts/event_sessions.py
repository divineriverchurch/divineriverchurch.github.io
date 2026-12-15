"""Session validation and multi-day progress helpers for events."""

from __future__ import annotations

import os
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Africa/Kampala"


class SessionError(ValueError):
    """Raised when an event session schedule is invalid."""


def _resolve_timezone(name: str | None = None) -> ZoneInfo:
    timezone_name = name or os.getenv("EVENT_TIMEZONE") or DEFAULT_TIMEZONE
    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise SessionError(f"Unknown timezone '{timezone_name}'") from exc


def _parse_aware_datetime(value: Any, field_name: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise SessionError(f"Session {field_name} must be an ISO datetime string")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise SessionError(
            f"Session {field_name} is not a valid ISO datetime: {value!r}"
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SessionError(
            f"Session {field_name} must include a timezone offset: {value!r}"
        )
    return parsed


def _resolve_now(now: Any, timezone: ZoneInfo) -> datetime:
    if now is None:
        env_now = os.getenv("BUILD_NOW")
        if env_now:
            try:
                parsed = datetime.fromisoformat(env_now.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone)
                return parsed.astimezone(timezone)
            except ValueError:
                pass
        return datetime.now(timezone)
    if isinstance(now, str):
        try:
            parsed = datetime.fromisoformat(now.replace("Z", "+00:00"))
        except ValueError as exc:
            raise SessionError(f"Invalid datetime: {now!r}") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone)
        return parsed.astimezone(timezone)
    if isinstance(now, datetime):
        parsed = now if now.tzinfo is not None else now.replace(tzinfo=timezone)
        return parsed.astimezone(timezone)
    if isinstance(now, date):
        return datetime(now.year, now.month, now.day, tzinfo=timezone)
    raise SessionError(f"Unsupported datetime value: {now!r}")


def _session_records(event_or_sessions: Any) -> list[dict[str, Any]]:
    if isinstance(event_or_sessions, dict):
        sessions = event_or_sessions.get("sessions")
        if sessions is None:
            return []
    else:
        sessions = event_or_sessions
    if not isinstance(sessions, list):
        raise SessionError("Event sessions must be a list")
    return sessions


def validate_sessions(sessions: Any) -> None:
    """Validate session fields, ordering, uniqueness, and non-overlap."""
    if not isinstance(sessions, list):
        raise SessionError("Event sessions must be a list")
    normalized: list[tuple[datetime, datetime, str]] = []
    seen_ids: set[str] = set()
    for index, session in enumerate(sessions):
        if not isinstance(session, dict):
            raise SessionError(f"Session {index + 1} must be an object")
        session_id = session.get("session_id")
        if not isinstance(session_id, str) or not session_id.strip():
            raise SessionError(f"Session {index + 1} requires a non-empty session_id")
        if session_id in seen_ids:
            raise SessionError(f"Duplicate session_id '{session_id}'")
        seen_ids.add(session_id)
        programme_day_id = session.get("programme_day_id")
        if (
            not isinstance(programme_day_id, str)
            or not programme_day_id.strip()
        ):
            raise SessionError(
                f"Session '{session_id}' requires a non-empty programme_day_id"
            )
        start_at = _parse_aware_datetime(session.get("start_at"), "start_at")
        end_at = _parse_aware_datetime(session.get("end_at"), "end_at")
        if end_at <= start_at:
            raise SessionError(
                f"Session '{session_id}' end_at must be after start_at"
            )
        normalized.append((start_at, end_at, session_id))
    normalized.sort(key=lambda item: (item[0], item[1], item[2]))
    for previous, current in zip(normalized, normalized[1:]):
        if current[0] < previous[1]:
            raise SessionError(
                f"Sessions '{previous[2]}' and '{current[2]}' overlap"
            )


def validate_event_sessions(event: dict[str, Any]) -> None:
    """Validate an event's optional sessions list."""
    sessions = event.get("sessions")
    if sessions is None:
        return
    validate_sessions(sessions)


def _normalized_sessions(event_or_sessions: Any) -> list[dict[str, Any]]:
    raw_sessions = _session_records(event_or_sessions)
    if not raw_sessions:
        return []
    validate_sessions(raw_sessions)
    normalized = []
    for session in raw_sessions:
        normalized.append(
            {
                "session_id": session["session_id"],
                "programme_day_id": session["programme_day_id"],
                "start_at": _parse_aware_datetime(session.get("start_at"), "start_at"),
                "end_at": _parse_aware_datetime(session.get("end_at"), "end_at"),
                "raw": session,
            }
        )
    normalized.sort(key=lambda item: (item["start_at"], item["end_at"]))
    return normalized


def _format_time_12(value: datetime) -> str:
    hour = value.hour % 12 or 12
    suffix = "AM" if value.hour < 12 else "PM"
    return f"{hour}:{value.minute:02d} {suffix}"


def format_session_datetime(value: datetime | str, timezone: ZoneInfo | None = None) -> str:
    """Format a session boundary for display."""
    if isinstance(value, str):
        value = _parse_aware_datetime(value, "datetime")
    tz = timezone or _resolve_timezone()
    local = value.astimezone(tz) if value.tzinfo else value.replace(tzinfo=tz)
    return f"{local.strftime('%A, %d %B %Y')}, {_format_time_12(local)}"


def format_session_label(session: dict[str, Any], timezone: ZoneInfo | None = None) -> str:
    """Return the display label for one normalized or raw session."""
    start_at = session.get("start_at")
    end_at = session.get("end_at")
    if not isinstance(start_at, datetime):
        start_at = _parse_aware_datetime(start_at, "start_at")
    if not isinstance(end_at, datetime):
        end_at = _parse_aware_datetime(end_at, "end_at")
    tz = timezone or _resolve_timezone()
    if start_at.date() == end_at.astimezone(tz).date():
        return (
            f"{format_session_datetime(start_at, tz)} to "
            f"{_format_time_12(end_at.astimezone(tz))}"
        )
    return (
        f"{format_session_datetime(start_at, tz)} to "
        f"{format_session_datetime(end_at, tz)}"
    )


def _empty_progress() -> dict[str, Any]:
    return {
        "has_sessions": False,
        "state": None,
        "total_days": None,
        "current_day": None,
        "current_programme_day_id": None,
        "day_label": None,
        "next_session": None,
        "next_session_label": None,
    }


def compute_session_progress(
    event_or_sessions: Any,
    now: datetime | date | str | None = None,
) -> dict[str, Any]:
    """Compute multi-day progress for an event with sessions.

    One session (for example 20:00-04:00) counts as one programme day when it
    has its own ``programme_day_id``. Sessions sharing a ``programme_day_id``
    are grouped into one programme day. During gaps the event stays in its
    active span and exposes ``next_session_label``.
    """
    sessions = _normalized_sessions(event_or_sessions)
    if not sessions:
        return _empty_progress()

    tz = _resolve_timezone()
    reference = _resolve_now(now, tz)

    day_ids: list[str] = []
    for session in sessions:
        day_id = session["programme_day_id"]
        if day_id not in day_ids:
            day_ids.append(day_id)
    total_days = len(day_ids)
    day_numbers = {day_id: index + 1 for index, day_id in enumerate(day_ids)}

    def session_payload(session: dict[str, Any]) -> dict[str, Any]:
        start_at = session["start_at"].astimezone(tz)
        end_at = session["end_at"].astimezone(tz)
        return {
            "session_id": session["session_id"],
            "programme_day_id": session["programme_day_id"],
            "start_at": start_at.isoformat(),
            "end_at": end_at.isoformat(),
            "label": format_session_label(session, tz),
        }

    first_session = sessions[0]
    last_session = sessions[-1]

    if reference < first_session["start_at"]:
        next_session = first_session
        state = "before"
        current_session = None
    elif reference >= last_session["end_at"]:
        next_session = None
        state = "after"
        current_session = None
    else:
        current_session = next(
            (
                session
                for session in sessions
                if session["start_at"] <= reference < session["end_at"]
            ),
            None,
        )
        future_sessions = [
            session for session in sessions if session["start_at"] > reference
        ]
        next_session = future_sessions[0] if future_sessions else None
        state = "in_session" if current_session is not None else "between"

    if state == "after":
        current_day = None
        day_label = None
        current_programme_day_id = None
    elif current_session is not None:
        current_programme_day_id = current_session["programme_day_id"]
        current_day = day_numbers[current_programme_day_id]
        day_label = f"Day {current_day} of {total_days}"
    else:
        current_programme_day_id = (
            next_session["programme_day_id"]
            if next_session is not None
            else first_session["programme_day_id"]
        )
        current_day = day_numbers[current_programme_day_id]
        day_label = f"Day {current_day} of {total_days}"

    next_payload = session_payload(next_session) if next_session else None
    next_label = (
        f"Next session: {next_payload['label']}" if next_payload is not None else None
    )

    return {
        "has_sessions": True,
        "state": state,
        "total_days": total_days,
        "current_day": current_day,
        "current_programme_day_id": current_programme_day_id,
        "day_label": day_label,
        "next_session": next_payload,
        "next_session_label": next_label,
    }
