"""Recurrence helpers for recurring church programmes.

DEC-05: Wednesday Mid Week Services (18:00-21:00) and the weekly
Wednesday Overnight Prayers (20:00-04:00) overlap by one hour from
20:00 to 21:00. Both times remain approved; this module only reports
the overlap and never rewrites either schedule.
"""

from __future__ import annotations

import calendar
import os
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Africa/Kampala"
WEEKDAYS = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]
WEEKDAY_INDEX = {name.lower(): idx for idx, name in enumerate(WEEKDAYS)}
SUPPORTED_RECURRENCE_TYPES = {"weekly", "monthly_last_weekday"}
VISIBILITY_MODES = {"day_of"}

# DEC-05: the owner-approved 00:00-to-00:00 window intentionally hides the
# overnight prayer card four hours before the 20:00-04:00 session ends.
# Changing visible_until_next_day to "04:00" would cover the full session.
DEFAULT_VISIBLE_FROM = "00:00"
DEFAULT_VISIBLE_UNTIL_NEXT_DAY = "00:00"


class RecurrenceError(ValueError):
    """Raised when a programme recurrence definition is invalid."""


def _get_timezone(name: str | None) -> ZoneInfo:
    timezone_name = name or DEFAULT_TIMEZONE
    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise RecurrenceError(f"Unknown timezone '{timezone_name}'") from exc


def _parse_hhmm(value: str, field_name: str = "time") -> time:
    if not isinstance(value, str):
        raise RecurrenceError(f"{field_name} must be an HH:MM string")
    parts = value.split(":")
    if len(parts) != 2:
        raise RecurrenceError(f"{field_name} must be an HH:MM string")
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError as exc:
        raise RecurrenceError(f"{field_name} must be an HH:MM string") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise RecurrenceError(f"{field_name} is out of range")
    return time(hour, minute)


def _weekday_index(value: str | int) -> int:
    if isinstance(value, int):
        if 0 <= value <= 6:
            return value
        raise RecurrenceError(f"Invalid weekday index: {value}")
    if isinstance(value, str):
        key = value.strip().lower()
        if key in WEEKDAY_INDEX:
            return WEEKDAY_INDEX[key]
    raise RecurrenceError(f"Invalid weekday: {value!r}")


def _resolve_timezone(programme: dict[str, Any]) -> ZoneInfo:
    recurrence = programme.get("recurrence") or {}
    timezone_name = (
        recurrence.get("timezone")
        or programme.get("timezone")
        or DEFAULT_TIMEZONE
    )
    return _get_timezone(timezone_name)


def resolve_now(
    now: datetime | date | str | None = None,
    timezone: ZoneInfo | str | None = None,
) -> datetime:
    tz = timezone if isinstance(timezone, ZoneInfo) else _get_timezone(timezone)
    if now is None:
        env_now = os.getenv("BUILD_NOW")
        if env_now:
            try:
                parsed = datetime.fromisoformat(env_now.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=tz)
                return parsed.astimezone(tz)
            except ValueError:
                pass
        return datetime.now(tz)
    if isinstance(now, str):
        try:
            parsed = datetime.fromisoformat(now.replace("Z", "+00:00"))
        except ValueError as exc:
            raise RecurrenceError(f"Invalid datetime: {now!r}") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz)
        return parsed.astimezone(tz)
    if isinstance(now, datetime):
        parsed = now if now.tzinfo is not None else now.replace(tzinfo=tz)
        return parsed.astimezone(tz)
    if isinstance(now, date):
        return datetime(now.year, now.month, now.day, tzinfo=tz)
    raise RecurrenceError(f"Unsupported datetime value: {now!r}")


def _parse_recurrence(programme: dict[str, Any]) -> dict[str, Any]:
    recurrence = programme.get("recurrence")
    if not isinstance(recurrence, dict):
        raise RecurrenceError("Programme recurrence must be an object")
    recurrence_type = recurrence.get("type") or programme.get("recurrence_type")
    if recurrence_type not in SUPPORTED_RECURRENCE_TYPES:
        raise RecurrenceError(
            f"Unsupported recurrence type: {recurrence_type!r}"
        )
    weekday_name = recurrence.get("weekday") or programme.get("day")
    weekday_index = _weekday_index(weekday_name)
    start_time = _parse_hhmm(
        recurrence.get("start_time") or programme.get("start_time"),
        "start_time",
    )
    end_time = _parse_hhmm(
        recurrence.get("end_time") or programme.get("end_time"),
        "end_time",
    )
    return {
        "type": recurrence_type,
        "weekday_index": weekday_index,
        "weekday": WEEKDAYS[weekday_index],
        "start_time": start_time,
        "end_time": end_time,
        "timezone": _resolve_timezone(programme),
    }


def _parse_visibility(programme: dict[str, Any]) -> dict[str, Any] | None:
    visibility = programme.get("visibility")
    if visibility is None:
        return None
    if not isinstance(visibility, dict):
        raise RecurrenceError("Programme visibility must be an object")
    mode = visibility.get("mode", "day_of")
    if mode not in VISIBILITY_MODES:
        raise RecurrenceError(f"Unsupported visibility mode: {mode!r}")
    return {
        "mode": mode,
        "visible_from": _parse_hhmm(
            visibility.get("visible_from", DEFAULT_VISIBLE_FROM),
            "visibility.visible_from",
        ),
        "visible_until_next_day": _parse_hhmm(
            visibility.get(
                "visible_until_next_day",
                DEFAULT_VISIBLE_UNTIL_NEXT_DAY,
            ),
            "visibility.visible_until_next_day",
        ),
    }


def validate_programme_recurrence(programme: dict[str, Any]) -> None:
    """Validate a programme's recurrence block and exception overrides."""
    if not programme.get("recurrence"):
        if programme.get("visibility"):
            raise RecurrenceError(
                "Programme visibility requires a recurrence definition"
            )
        return
    parsed = _parse_recurrence(programme)
    _parse_visibility(programme)
    exceptions = programme.get("exceptions", [])
    if exceptions is None:
        exceptions = []
    if not isinstance(exceptions, list):
        raise RecurrenceError("Programme exceptions must be a list")
    for exception in exceptions:
        if isinstance(exception, str):
            try:
                date.fromisoformat(exception)
            except ValueError as exc:
                raise RecurrenceError(
                    f"Invalid exception date: {exception!r}"
                ) from exc
            continue
        if not isinstance(exception, dict):
            raise RecurrenceError("Programme exception must be an object or ISO date")
        if exception.get("date"):
            try:
                date.fromisoformat(str(exception["date"]))
            except ValueError as exc:
                raise RecurrenceError(
                    f"Invalid exception date: {exception['date']!r}"
                ) from exc
        if exception.get("start_time"):
            _parse_hhmm(exception["start_time"], "exception start_time")
        if exception.get("end_time"):
            _parse_hhmm(exception["end_time"], "exception end_time")
        for key in ("start_at", "end_at"):
            if exception.get(key):
                parsed_at = datetime.fromisoformat(
                    str(exception[key]).replace("Z", "+00:00")
                )
                if parsed_at.tzinfo is None:
                    raise RecurrenceError(
                        f"Exception {key} must include a timezone offset"
                    )
        if parsed["type"] == "monthly_last_weekday":
            if exception.get("cancelled") and not exception.get("date"):
                raise RecurrenceError(
                    "Monthly exceptions must provide a cancellation date"
                )


def _exceptions_by_date(
    programme: dict[str, Any],
    tz: ZoneInfo,
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    exceptions = programme.get("exceptions", [])
    if exceptions is None:
        return result
    for exception in exceptions:
        if isinstance(exception, str):
            result[exception] = exception
            continue
        if not isinstance(exception, dict):
            continue
        date_key = (
            exception.get("date")
            or exception.get("occurrence_date")
            or exception.get("start_date")
        )
        if not date_key and exception.get("start_at"):
            parsed_at = datetime.fromisoformat(
                str(exception["start_at"]).replace("Z", "+00:00")
            )
            date_key = parsed_at.astimezone(tz).date().isoformat()
        if date_key:
            result[str(date_key)[:10]] = exception
    return result


def _is_cancelled(exception: Any) -> bool:
    if isinstance(exception, str):
        return True
    if not isinstance(exception, dict):
        return False
    return bool(
        exception.get("cancelled")
        or exception.get("status") == "cancelled"
        or exception.get("type") == "cancelled"
    )


def _build_occurrence(
    programme: dict[str, Any],
    occurrence_date: date,
    parsed: dict[str, Any],
    exception: Any = None,
) -> dict[str, Any]:
    tz: ZoneInfo = parsed["timezone"]
    start_time = parsed["start_time"]
    end_time = parsed["end_time"]
    if isinstance(exception, dict):
        if exception.get("start_time"):
            start_time = _parse_hhmm(exception["start_time"], "exception start_time")
        if exception.get("end_time"):
            end_time = _parse_hhmm(exception["end_time"], "exception end_time")
        if exception.get("start_at"):
            start_at = datetime.fromisoformat(
                str(exception["start_at"]).replace("Z", "+00:00")
            ).astimezone(tz)
        else:
            start_at = datetime.combine(occurrence_date, start_time, tzinfo=tz)
        if exception.get("end_at"):
            end_at = datetime.fromisoformat(
                str(exception["end_at"]).replace("Z", "+00:00")
            ).astimezone(tz)
        else:
            end_date = (
                occurrence_date
                if end_time > start_time
                else occurrence_date + timedelta(days=1)
            )
            end_at = datetime.combine(end_date, end_time, tzinfo=tz)
    else:
        start_at = datetime.combine(occurrence_date, start_time, tzinfo=tz)
        end_date = (
            occurrence_date
            if end_time > start_time
            else occurrence_date + timedelta(days=1)
        )
        end_at = datetime.combine(end_date, end_time, tzinfo=tz)
    if end_at <= start_at:
        raise RecurrenceError(
            f"Programme '{programme.get('id')}' occurrence end must be after start"
        )
    timezone_name = getattr(tz, "key", str(tz))
    return {
        "programme_id": programme.get("id"),
        "name": programme.get("name"),
        "start_date": start_at.date(),
        "end_date": end_at.date(),
        "start_at": start_at,
        "end_at": end_at,
        "start_at_iso": start_at.isoformat(),
        "end_at_iso": end_at.isoformat(),
        "timezone": timezone_name,
        "exception_applied": bool(exception is not None and isinstance(exception, dict)),
    }


def _last_weekday_of_month(year: int, month: int, weekday_index: int) -> date:
    last_day = calendar.monthrange(year, month)[1]
    candidate = date(year, month, last_day)
    offset = (candidate.weekday() - weekday_index) % 7
    return candidate - timedelta(days=offset)


def _is_occurrence_date(day: date, parsed: dict[str, Any]) -> bool:
    if parsed["type"] == "weekly":
        return day.weekday() == parsed["weekday_index"]
    return day == _last_weekday_of_month(
        day.year,
        day.month,
        parsed["weekday_index"],
    )


def _visibility_anchor(
    now: datetime,
    visible_from: time,
    visible_until_next_day: time,
) -> date | None:
    now_time = now.timetz().replace(tzinfo=None)
    if visible_from == visible_until_next_day:
        if now_time >= visible_from:
            return now.date()
        return now.date() - timedelta(days=1)
    if visible_until_next_day > visible_from:
        if visible_from <= now_time < visible_until_next_day:
            return now.date()
        return None
    if now_time >= visible_from:
        return now.date()
    if now_time < visible_until_next_day:
        return now.date() - timedelta(days=1)
    return None


def get_programme_visibility(
    programme: dict[str, Any],
    now: datetime | date | str | None = None,
) -> dict[str, Any] | None:
    """Return day-of visibility metadata for a gated programme."""
    config = _parse_visibility(programme)
    if config is None:
        return None
    parsed = _parse_recurrence(programme)
    tz: ZoneInfo = parsed["timezone"]
    now_dt = resolve_now(now, tz)
    anchor = _visibility_anchor(
        now_dt,
        config["visible_from"],
        config["visible_until_next_day"],
    )
    exceptions = _exceptions_by_date(programme, tz)
    is_visible = bool(
        anchor is not None
        and _is_occurrence_date(anchor, parsed)
        and anchor.isoformat() not in exceptions
    )
    return {
        "mode": config["mode"],
        "programme_id": programme.get("id"),
        "recurrence_kind": parsed["type"],
        "target_weekday": parsed["weekday"],
        # JavaScript Date uses Sunday=0; Python weekday() uses Monday=0.
        "target_weekday_index": (parsed["weekday_index"] + 1) % 7,
        "timezone": getattr(tz, "key", str(tz)),
        "visible_from": config["visible_from"].strftime("%H:%M"),
        "visible_until_next_day": config[
            "visible_until_next_day"
        ].strftime("%H:%M"),
        "exceptions": sorted(exceptions),
        "is_visible_today": is_visible,
    }


def _iter_occurrences(
    programme: dict[str, Any],
    start_date: date,
    parsed: dict[str, Any],
    max_candidates: int = 500,
):
    exceptions = _exceptions_by_date(programme, parsed["timezone"])
    if parsed["type"] == "weekly":
        delta = (parsed["weekday_index"] - start_date.weekday()) % 7
        first_date = start_date + timedelta(days=delta)
        for index in range(max_candidates):
            occurrence_date = first_date + timedelta(days=7 * index)
            exception = exceptions.get(occurrence_date.isoformat())
            if exception is not None and _is_cancelled(exception):
                continue
            yield _build_occurrence(programme, occurrence_date, parsed, exception)
        return

    year, month = start_date.year, start_date.month
    emitted = 0
    while emitted < max_candidates:
        occurrence_date = _last_weekday_of_month(
            year,
            month,
            parsed["weekday_index"],
        )
        if occurrence_date >= start_date:
            exception = exceptions.get(occurrence_date.isoformat())
            if exception is None or not _is_cancelled(exception):
                emitted += 1
                yield _build_occurrence(programme, occurrence_date, parsed, exception)
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1


def generate_occurrences(
    programme: dict[str, Any],
    start: datetime | date | str | None = None,
    count: int = 5,
    *,
    timezone: ZoneInfo | str | None = None,
) -> list[dict[str, Any]]:
    """Generate bounded occurrences starting on or after ``start``."""
    if count <= 0:
        return []
    parsed = _parse_recurrence(programme)
    if isinstance(start, datetime):
        start_date = resolve_now(start, parsed["timezone"]).date()
    elif isinstance(start, date):
        start_date = start
    elif isinstance(start, str):
        start_date = resolve_now(start, parsed["timezone"]).date()
    else:
        start_date = resolve_now(None, parsed["timezone"]).date()
    occurrences: list[dict[str, Any]] = []
    for occurrence in _iter_occurrences(
        programme,
        start_date,
        parsed,
        max_candidates=max(count * 20, 100),
    ):
        occurrences.append(occurrence)
        if len(occurrences) >= count:
            break
    return occurrences


def next_occurrences(
    programme: dict[str, Any],
    after: datetime | date | str | None = None,
    count: int = 3,
    *,
    timezone: ZoneInfo | str | None = None,
) -> list[dict[str, Any]]:
    """Return upcoming/current occurrences whose end is after ``after``.

    An occurrence ending exactly at ``after`` is already finished, so an
    overnight meeting after its 04:00 end advances to the next date/month.
    """
    if count <= 0:
        return []
    parsed = _parse_recurrence(programme)
    tz = parsed["timezone"] if timezone is None else (
        timezone if isinstance(timezone, ZoneInfo) else _get_timezone(timezone)
    )
    reference = resolve_now(after, tz)
    scan_date = reference.date() - timedelta(days=2)
    occurrences: list[dict[str, Any]] = []
    for occurrence in _iter_occurrences(
        programme,
        scan_date,
        parsed,
        max_candidates=max(count * 24, 120),
    ):
        if occurrence["end_at"] <= reference:
            continue
        occurrences.append(occurrence)
        if len(occurrences) >= count:
            break
    return occurrences


def _format_time_12(value: time) -> str:
    hour = value.hour % 12 or 12
    suffix = "AM" if value.hour < 12 else "PM"
    return f"{hour}:{value.minute:02d} {suffix}"


def _end_weekday(parsed: dict[str, Any]) -> str:
    starts = parsed["start_time"]
    ends = parsed["end_time"]
    index = parsed["weekday_index"]
    if ends <= starts:
        index = (index + 1) % 7
    return WEEKDAYS[index]


def describe_recurrence(programme: dict[str, Any]) -> str:
    """Return a human-readable description of a programme recurrence."""
    parsed = _parse_recurrence(programme)
    tz_name = getattr(parsed["timezone"], "key", str(parsed["timezone"]))
    start_label = _format_time_12(parsed["start_time"])
    end_label = _format_time_12(parsed["end_time"])
    end_day = _end_weekday(parsed)
    if parsed["type"] == "weekly":
        return (
            f"Every {parsed['weekday']}, {start_label} to "
            f"{end_day} {end_label} ({tz_name})"
        )
    return (
        f"Last {parsed['weekday']} of every month, {start_label} to "
        f"{end_day} {end_label} ({tz_name})"
    )


def format_occurrence_display(occurrence: dict[str, Any]) -> str:
    start_at: datetime = occurrence["start_at"]
    end_at: datetime = occurrence["end_at"]
    start_label = _format_time_12(start_at.timetz().replace(tzinfo=None))
    end_label = _format_time_12(end_at.timetz().replace(tzinfo=None))
    return (
        f"{start_at.strftime('%A, %d %B %Y')}, {start_label} to "
        f"{end_at.strftime('%A, %d %B %Y')}, {end_label}"
    )


def occurrence_to_template_dict(occurrence: dict[str, Any]) -> dict[str, Any]:
    return {
        "programme_id": occurrence.get("programme_id"),
        "start_date": occurrence["start_date"].isoformat(),
        "end_date": occurrence["end_date"].isoformat(),
        "start_at": occurrence["start_at_iso"],
        "end_at": occurrence["end_at_iso"],
        "display": format_occurrence_display(occurrence),
        "exception_applied": occurrence.get("exception_applied", False),
    }


def detect_schedule_overlaps(
    programmes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Report timetable overlaps without altering any approved times.

    DEC-05 is emitted for the Wednesday 20:00-21:00 overlap between
    Mid Week Services and Wednesday Overnight Prayers.
    """
    findings: list[dict[str, Any]] = []
    weekly_records = []
    for programme in programmes:
        if not programme.get("published", False):
            continue
        if programme.get("day") not in WEEKDAYS:
            continue
        try:
            start = _parse_hhmm(programme.get("start_time"), "start_time")
            end = _parse_hhmm(programme.get("end_time"), "end_time")
        except RecurrenceError:
            continue
        if end <= start:
            end_dt = datetime.combine(
                date(2000, 1, 1) + timedelta(days=1),
                end,
            )
        else:
            end_dt = datetime.combine(date(2000, 1, 1), end)
        start_dt = datetime.combine(date(2000, 1, 1), start)
        weekly_records.append(
            {
                "programme": programme,
                "day": programme.get("day"),
                "start_dt": start_dt,
                "end_dt": end_dt,
            }
        )
    for left_index, left in enumerate(weekly_records):
        for right in weekly_records[left_index + 1:]:
            if left["day"] != right["day"]:
                continue
            overlap_start = max(left["start_dt"], right["start_dt"])
            overlap_end = min(left["end_dt"], right["end_dt"])
            if overlap_start < overlap_end:
                ids = {
                    left["programme"].get("id"),
                    right["programme"].get("id"),
                }
                code = "DEC-05" if "mid-week-services" in ids and "wednesday-overnight-prayers" in ids else "SCHEDULE-OVERLAP"
                findings.append(
                    {
                        "code": code,
                        "day": left["day"],
                        "programme_ids": sorted(str(item) for item in ids),
                        "overlap_start": overlap_start.strftime("%H:%M"),
                        "overlap_end": overlap_end.strftime("%H:%M"),
                        "message": (
                            f"{code}: {left['day']} programmes overlap from "
                            f"{overlap_start.strftime('%H:%M')} to "
                            f"{overlap_end.strftime('%H:%M')}; both times remain approved."
                        ),
                    }
                )
    return findings
