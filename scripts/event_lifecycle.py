
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from scripts.event_sessions import (
    SessionError,
    compute_session_progress,
    validate_event_sessions,
)

PROJECT_ROOT = Path(".").resolve()
DATA_DIR = PROJECT_ROOT / "src" / "data"
EVENT_POLICY_PATH = DATA_DIR / "event_policy.json"

# SHA-256 fingerprints of the committed 2026 planner fixtures. Fixture
# detection is by content, not filename, so a renamed or copied file stays
# blocked from publication.
KNOWN_FIXTURE_SHA256 = frozenset(
    {
        "32d98ed8ccb3beaacad9d26adc4d18d693c3b1eafd2263af66c573a73f600003",
        "6f2253c7c715bd9d82a4dda92a21e0f9636fe8c4acf85146fb4eff519b21f80d",
    }
)
KNOWN_FIXTURE_NORMALIZED_SHA256 = frozenset(
    {
        "4126cd5d157da4e1533132f863a256d6e8e40181f58ec93595114ac4ee17fb5c",
        "091e65c9eac036cad836138a47fb5e6fd3d2b40b8e67a56411d8992dff08be93",
    }
)
FIXTURE_SOURCE_REF_PREFIXES = ("events_2026_",)
FIXTURE_ID_PREFIXES = ("test-event-", "test-fixture-")
DISALLOWED_STATES = frozenset(
    {
        "draft",
        "pending",
        "pending_review",
        "rejected",
        "withheld",
        "cancelled",
        "canceled",
        "postponed",
        "test",
    }
)
EDITORIAL_APPROVAL_FIELDS = (
    "editorial",
    "editorial_status",
    "review_status",
    "approval_status",
)
ADMIN_STATES = frozenset({"scheduled", "cancelled", "canceled", "postponed"})
PUBLISH_FROM_OVERRIDE_FIELDS = (
    "publish_from",
    "publish_from_override",
    "publish_override",
    "release_from",
    "public_from",
)
HISTORICAL_APPROVAL_FIELD = "historical_approved"
_ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}"
    r"(?::\d{2}(?:\.\d{1,6})?)?"
    r"(?:Z|[+-]\d{2}:\d{2})?$"
)


def _normalise_state(value: Any) -> str | None:
    if value is None:
        return None
    normalised = "_".join(
        str(value).strip().lower().replace("-", " ").split()
    )
    return normalised or None


def _normalise_present_state(
    field: str,
    value: Any,
    errors: list[str],
) -> str | None:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{field} has invalid state value {value!r}")
        return None
    return _normalise_state(value)


def is_test_fixture_event(event: dict[str, Any]) -> bool:
    if event.get("is_test_fixture") is True or event.get("test") is True:
        return True
    digest = event.get("source_sha256")
    if isinstance(digest, str) and digest.lower() in KNOWN_FIXTURE_SHA256:
        return True
    source_ref = str(event.get("source_ref") or "")
    if any(source_ref.startswith(prefix) for prefix in FIXTURE_SOURCE_REF_PREFIXES):
        return True
    event_id = str(event.get("id") or "")
    if event_id.startswith(FIXTURE_ID_PREFIXES):
        return True
    return False


def load_event_policy() -> dict[str, Any]:
    if not EVENT_POLICY_PATH.exists():
        return {
            "default_publish_lead_months": 2,
            "archive_look_back_months": None,
            "timezone": "Africa/Kampala",
        }
    with open(EVENT_POLICY_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _resolve_build_now() -> datetime:
    build_now_str = os.getenv("BUILD_NOW")
    if build_now_str:
        try:
            return datetime.fromisoformat(build_now_str)
        except (ValueError, TypeError):
            pass
    return datetime.now(ZoneInfo("Africa/Kampala"))


def _clamp_day_to_month(day: int, month: int, year: int) -> int:
    leap_year = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
    _month_days = [
        31,
        29 if leap_year else 28,
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ]
    return min(day, _month_days[month - 1])


def _resolve_build_date(build_now=None) -> date:
    if build_now is None:
        build_now = _resolve_build_now()
    if isinstance(build_now, datetime):
        if build_now.tzinfo is not None:
            build_now = build_now.astimezone(ZoneInfo("Africa/Kampala"))
        return build_now.date()
    if isinstance(build_now, date):
        return build_now
    if isinstance(build_now, str):
        try:
            parsed = datetime.fromisoformat(build_now.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone(ZoneInfo("Africa/Kampala"))
            return parsed.date()
        except ValueError:
            pass
    return _resolve_build_now().date()


def _resolve_build_datetime(build_now=None) -> datetime:
    if isinstance(build_now, datetime):
        if build_now.tzinfo is None:
            return build_now.replace(tzinfo=ZoneInfo("Africa/Kampala"))
        return build_now.astimezone(ZoneInfo("Africa/Kampala"))
    if isinstance(build_now, str):
        try:
            parsed = datetime.fromisoformat(build_now.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=ZoneInfo("Africa/Kampala"))
            return parsed.astimezone(ZoneInfo("Africa/Kampala"))
        except ValueError:
            pass
    if isinstance(build_now, date):
        return datetime(
            build_now.year,
            build_now.month,
            build_now.day,
            tzinfo=ZoneInfo("Africa/Kampala"),
        )
    resolved = _resolve_build_now()
    if resolved.tzinfo is None:
        return resolved.replace(tzinfo=ZoneInfo("Africa/Kampala"))
    return resolved.astimezone(ZoneInfo("Africa/Kampala"))


def _event_bounds(event, tz):
    """Return (start, end_exclusive, has_explicit_times) in local time."""
    event_date_str = event.get("date")
    end_date_str = event.get("end_date") or event_date_str
    try:
        event_date = date.fromisoformat(event_date_str)
        end_date = date.fromisoformat(end_date_str)
    except (TypeError, ValueError):
        return None, None, False
    if end_date < event_date:
        return None, None, False

    sessions = event.get("sessions")
    if isinstance(sessions, list) and sessions:
        starts = []
        ends = []
        for session in sessions:
            if not isinstance(session, dict):
                continue
            try:
                if session.get("start_at"):
                    starts.append(datetime.fromisoformat(str(session["start_at"]).replace("Z", "+00:00")).astimezone(tz))
                if session.get("end_at"):
                    ends.append(datetime.fromisoformat(str(session["end_at"]).replace("Z", "+00:00")).astimezone(tz))
            except ValueError:
                continue
        if starts and ends:
            return min(starts), max(ends), True

    start_time = event.get("start_time")
    end_time = event.get("end_time")
    if start_time and end_time:
        try:
            start_clock = datetime.strptime(str(start_time), "%H:%M").time()
            end_clock = datetime.strptime(str(end_time), "%H:%M").time()
        except ValueError:
            start_clock = end_clock = None
        if start_clock and end_clock:
            start_dt = datetime.combine(event_date, start_clock, tzinfo=tz)
            end_dt = datetime.combine(end_date, end_clock, tzinfo=tz)
            if end_dt <= start_dt:
                end_dt = end_dt + timedelta(days=1)
            return start_dt, end_dt, True

    start_dt = datetime.combine(event_date, datetime.min.time(), tzinfo=tz)
    end_dt = datetime.combine(end_date, datetime.min.time(), tzinfo=tz)
    end_dt = end_dt + timedelta(days=1)
    return start_dt, end_dt, False


def _parse_publish_from_override(
    value: Any,
    timezone: ZoneInfo,
) -> tuple[datetime | None, str | None, str | None]:
    if isinstance(value, bool) or not isinstance(value, str):
        return (
            None,
            None,
            f"publish_from must be an ISO date or datetime string, got {value!r}",
        )
    if _ISO_DATE_PATTERN.fullmatch(value):
        try:
            parsed_date = date.fromisoformat(value)
        except ValueError:
            return None, None, f"publish_from is not a valid calendar date: {value!r}"
        parsed_dt = datetime.combine(
            parsed_date,
            datetime.min.time(),
            tzinfo=timezone,
        )
        return parsed_dt, parsed_date.isoformat(), None
    if _ISO_DATETIME_PATTERN.fullmatch(value):
        try:
            parsed_dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None, None, f"publish_from is not a valid ISO datetime: {value!r}"
        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.replace(tzinfo=timezone)
        else:
            parsed_dt = parsed_dt.astimezone(timezone)
        return parsed_dt, parsed_dt.isoformat(), None
    return (
        None,
        None,
        f"publish_from must be an ISO date or datetime: {value!r}",
    )


def evaluate_event_lifecycle(event, policy, build_now=None):
    """Single fail-closed approval, publish-window, and temporal decision."""
    timezone_name = (
        policy.get("timezone", "Africa/Kampala")
        if isinstance(policy, dict)
        else "Africa/Kampala"
    )
    tz = ZoneInfo(timezone_name or "Africa/Kampala")
    build_dt = _resolve_build_datetime(build_now)
    lead_months = (
        policy.get("default_publish_lead_months", 2)
        if isinstance(policy, dict)
        else 2
    )
    diagnostics: list[str] = []
    validation_errors: list[str] = []

    editorial_candidates: list[tuple[str, str]] = []
    admin_candidates: list[tuple[str, str]] = []
    editorial_had_invalid = False
    admin_had_invalid = False

    for field in EDITORIAL_APPROVAL_FIELDS:
        if field not in event:
            continue
        raw_value = event.get(field)
        normalised = _normalise_present_state(
            field,
            raw_value,
            validation_errors,
        )
        if normalised is None:
            editorial_had_invalid = True
            continue
        if normalised == "approved" or normalised in DISALLOWED_STATES:
            editorial_candidates.append((field, normalised))
        else:
            editorial_had_invalid = True
            validation_errors.append(
                f"{field} value {raw_value!r} is not a valid editorial/approval state"
            )

    if "admin_state" in event:
        raw_admin = event.get("admin_state")
        normalised_admin = _normalise_present_state(
            "admin_state",
            raw_admin,
            validation_errors,
        )
        if normalised_admin is None:
            admin_had_invalid = True
        elif normalised_admin in ADMIN_STATES:
            admin_candidates.append(("admin_state", normalised_admin))
        elif normalised_admin in DISALLOWED_STATES or normalised_admin == "approved":
            admin_candidates.append(("admin_state", normalised_admin))
            if normalised_admin == "approved":
                validation_errors.append(
                    "admin_state value 'approved' is not a valid administrative state"
                )
        else:
            admin_had_invalid = True
            validation_errors.append(
                f"unknown state {raw_admin!r} in admin_state"
            )

    if "status" in event:
        raw_status = event.get("status")
        normalised_status = _normalise_present_state(
            "status",
            raw_status,
            validation_errors,
        )
        if normalised_status is None:
            editorial_had_invalid = True
            admin_had_invalid = True
        elif normalised_status in {"approved", "published"}:
            editorial_candidates.append(("status", "approved"))
        elif normalised_status == "scheduled":
            admin_candidates.append(("status", "scheduled"))
        elif normalised_status in {"cancelled", "canceled", "postponed"}:
            admin_candidates.append(("status", normalised_status))
        elif normalised_status in DISALLOWED_STATES:
            editorial_candidates.append(("status", normalised_status))
        else:
            editorial_had_invalid = True
            admin_had_invalid = True
            validation_errors.append(
                f"unknown state {raw_status!r} in status"
            )

    editorial_values = list(dict.fromkeys(
        value for _field, value in editorial_candidates
    ))
    admin_values = list(dict.fromkeys(
        value for _field, value in admin_candidates
    ))
    if len(editorial_values) > 1:
        detail = ", ".join(
            f"{field}={value}" for field, value in editorial_candidates
        )
        validation_errors.append(f"conflicting approval states: {detail}")
    if len(admin_values) > 1:
        detail = ", ".join(
            f"{field}={value}" for field, value in admin_candidates
        )
        validation_errors.append(f"conflicting administrative states: {detail}")

    published_present = "published" in event
    published_valid = False
    published_value = False
    if published_present:
        raw_published = event.get("published")
        if not isinstance(raw_published, bool):
            validation_errors.append(
                f"published must be true or false, got {raw_published!r}"
            )
        else:
            published_valid = True
            published_value = raw_published

    if editorial_had_invalid:
        editorial = "invalid"
    elif editorial_values:
        editorial = editorial_values[0] if len(editorial_values) == 1 else "conflict"
    elif published_valid and published_value is True:
        editorial = "approved"
    else:
        editorial = "draft"

    if admin_had_invalid:
        administrative = "invalid"
    elif admin_values:
        administrative = admin_values[0] if len(admin_values) == 1 else "conflict"
    elif published_valid and published_value is True:
        administrative = "scheduled"
    else:
        administrative = "draft"

    if not published_present:
        diagnostics.append("published must be explicitly true for public visibility")
    elif not published_valid:
        diagnostics.append("published has an invalid boolean value")
    elif published_value is False:
        diagnostics.append("published is false")
    if editorial != "approved":
        if editorial in DISALLOWED_STATES:
            diagnostics.append(
                f"editorial state {editorial!r} is disallowed for publication"
            )
        elif editorial == "conflict":
            diagnostics.append("conflicting approval states block publication")
        elif editorial == "invalid":
            diagnostics.append("invalid editorial state blocks publication")
    if administrative != "scheduled":
        if administrative in DISALLOWED_STATES:
            diagnostics.append(
                f"administrative state {administrative!r} is disallowed"
            )
        elif administrative == "conflict":
            diagnostics.append("conflicting administrative states block publication")
        elif administrative == "invalid":
            diagnostics.append("invalid administrative state blocks publication")

    if editorial == "approved" and (
        not published_present or not published_valid or published_value is not True
    ):
        validation_errors.append(
            "conflicting approval flags: editorial approved requires published=true"
        )
    if published_valid and published_value is True:
        if editorial in DISALLOWED_STATES:
            diagnostics.append(
                f"conflicting approval flags: published=true with editorial={editorial}"
            )
        if administrative in DISALLOWED_STATES:
            diagnostics.append(
                "conflicting approval flags: "
                f"published=true with admin_state={administrative}"
            )

    historical_approved: bool | None = None
    historical_blocked_all = False
    if HISTORICAL_APPROVAL_FIELD in event:
        raw_historical = event.get(HISTORICAL_APPROVAL_FIELD)
        if not isinstance(raw_historical, bool):
            historical_blocked_all = True
            validation_errors.append(
                f"{HISTORICAL_APPROVAL_FIELD} must be true or false, got {raw_historical!r}"
            )
            diagnostics.append(
                f"{HISTORICAL_APPROVAL_FIELD} has an invalid boolean value"
            )
        else:
            historical_approved = raw_historical
            if raw_historical is False:
                historical_blocked_all = True
                diagnostics.append(
                    f"{HISTORICAL_APPROVAL_FIELD} is false; record blocked from all public collections"
                )

    event_date_str = event.get("date")
    try:
        event_date = date.fromisoformat(event_date_str) if event_date_str else None
    except (TypeError, ValueError):
        event_date = None

    publish_from_fields = [
        field for field in PUBLISH_FROM_OVERRIDE_FIELDS if field in event
    ]
    publish_blocked = False
    if len(publish_from_fields) > 1:
        publish_blocked = True
        validation_errors.append(
            "conflicting publish_from override fields: "
            + ", ".join(publish_from_fields)
        )
    unauthorized_fields = [
        field for field in publish_from_fields if field != "publish_from"
    ]
    if unauthorized_fields:
        publish_blocked = True
        validation_errors.append(
            "unauthorized publish_from override field(s): "
            + ", ".join(unauthorized_fields)
        )

    publish_from_dt: datetime | None = None
    publish_from_value: str | None = None
    if "publish_from" in event:
        parsed_dt, parsed_value, publish_error = _parse_publish_from_override(
            event.get("publish_from"),
            tz,
        )
        if publish_error:
            publish_blocked = True
            validation_errors.append(publish_error)
            diagnostics.append(publish_error)
        elif not publish_blocked:
            publish_from_dt = parsed_dt
            publish_from_value = parsed_value
    elif not publish_blocked and event_date is not None:
        year = event_date.year
        month = event_date.month - lead_months
        while month <= 0:
            month += 12
            year -= 1
        computed_publish_from = date(
            year,
            month,
            _clamp_day_to_month(event_date.day, month, year),
        )
        publish_from_dt = datetime.combine(
            computed_publish_from,
            datetime.min.time(),
            tzinfo=tz,
        )
        publish_from_value = computed_publish_from.isoformat()

    if publish_blocked and not any(
        "publish_from" in message for message in diagnostics
    ):
        diagnostics.append("invalid publish_from override blocks publication")

    has_sessions = bool(event.get("sessions"))
    session_progress = None
    if has_sessions:
        validate_event_sessions(event)
        session_progress = compute_session_progress(event, build_dt)

    start_dt, end_dt, has_times = _event_bounds(event, tz)
    if start_dt is None or end_dt is None:
        diagnostics.append("event has invalid or missing date/end_date bounds")
    is_fixture = is_test_fixture_event(event)
    if is_fixture:
        validation_errors.append("test fixture event cannot be published")
        diagnostics.append("test fixture event excluded from public collections")

    approval_ok = (
        published_present
        and published_valid
        and published_value is True
        and editorial == "approved"
        and administrative == "scheduled"
        and not validation_errors
    )
    eligible_base = (
        approval_ok
        and not historical_blocked_all
        and not publish_blocked
        and not is_fixture
        and start_dt is not None
        and end_dt is not None
    )

    temporal = "Excluded"
    is_public_eligible = False
    if eligible_base:
        if publish_from_dt is not None and build_dt < publish_from_dt:
            temporal = "Scheduled"
        elif build_dt >= end_dt:
            temporal = "Previous"
        elif build_dt >= start_dt:
            temporal = "Ongoing"
        else:
            temporal = "Upcoming"
        if temporal == "Previous" and historical_approved is not True:
            temporal = "Excluded"
            message = (
                f"{HISTORICAL_APPROVAL_FIELD}=true is required before inclusion "
                "in Previous Events or the archive"
            )
            diagnostics.append(message)
            validation_errors.append(message)
        else:
            is_public_eligible = True

    unique_errors = list(dict.fromkeys(validation_errors))
    unique_diagnostics = list(
        dict.fromkeys(diagnostics + unique_errors)
    )
    is_visible = is_public_eligible and temporal in ("Upcoming", "Ongoing")
    return {
        "editorial": editorial,
        "administrative": administrative,
        "temporal": temporal,
        "publish_from": publish_from_value,
        "is_visible_on_home": is_visible,
        "is_public_eligible": is_public_eligible,
        "is_test_fixture": is_fixture,
        "historical_approved": historical_approved,
        "diagnostics": unique_diagnostics,
        "validation_errors": unique_errors,
        "reason": "; ".join(unique_diagnostics) if unique_diagnostics else None,
        "start_at": start_dt.isoformat() if start_dt else None,
        "end_at": end_dt.isoformat() if end_dt else None,
        "has_explicit_times": has_times,
        "has_sessions": has_sessions,
        "day_label": session_progress.get("day_label") if session_progress else None,
        "next_session_label": (
            session_progress.get("next_session_label") if session_progress else None
        ),
        "session_progress": session_progress,
    }


def compute_event_status(event, policy, build_now=None):
    return evaluate_event_lifecycle(event, policy, build_now)


def _enrich_event_with_status(event, status):
    enriched = dict(event)
    enriched["event_status"] = status
    enriched["day_label"] = status.get("day_label")
    enriched["next_session_label"] = status.get("next_session_label")
    enriched["session_progress"] = status.get("session_progress")

    final_date_value = event.get("end_date") or event.get("date")

    if final_date_value:
        try:
            final_date = date.fromisoformat(final_date_value)
            enriched["display_end_date"] = (
                f"{final_date.strftime('%A')}, "
                f"{final_date.day} "
                f"{final_date.strftime('%B')} "
                f"{final_date.year}"
            )
        except (TypeError, ValueError):
            enriched["display_end_date"] = event.get("display_date")

    return enriched


def enrich_event_for_display(event, policy, build_now=None, status=None):
    if status is None:
        status = compute_event_status(event, policy, build_now)
    return _enrich_event_with_status(event, status)


def _resolve_look_back_months(policy: dict[str, Any]):
    decisions = policy.get("decisions", {})
    if isinstance(decisions, dict):
        dec_01 = decisions.get("DEC-01")
        if isinstance(dec_01, dict):
            return dec_01.get("archive_look_back_months")
    return policy.get("archive_look_back_months")


def _subtract_calendar_months(value: date, months: int) -> date:
    month_index = value.month - 1 - months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = _clamp_day_to_month(value.day, month, year)
    return date(year, month, day)


def compute_event_collections(events, policy, build_now=None):
    build_date = _resolve_build_date(build_now)
    look_back_months = _resolve_look_back_months(policy)
    collections = {
        "upcoming": [],
        "ongoing": [],
        "previous": [],
        "archived": [],
    }
    for event in events:
        if not isinstance(event, dict):
            continue
        status = evaluate_event_lifecycle(event, policy, build_now)
        enriched = _enrich_event_with_status(event, status)
        if not status["is_public_eligible"]:
            continue
        if status["temporal"] == "Upcoming":
            collections["upcoming"].append(enriched)
        elif status["temporal"] == "Ongoing":
            collections["ongoing"].append(enriched)
        elif status["temporal"] == "Previous":
            collections["previous"].append(enriched)
    start_key = lambda e: e["event_status"].get("start_at") or "9999-12-31"
    end_key = lambda e: e["event_status"].get("end_at") or "1970-01-01"
    collections["upcoming"].sort(key=start_key)
    collections["ongoing"].sort(key=start_key)
    collections["previous"].sort(key=end_key, reverse=True)

    if isinstance(look_back_months, int) and look_back_months > 0:
        cutoff = _subtract_calendar_months(
            build_date,
            look_back_months,
        ).isoformat()
        recent: list[dict[str, Any]] = []
        archived: list[dict[str, Any]] = []
        for event in collections["previous"]:
            final_date = (
                event.get("end_date")
                or event.get("date")
                or "1970-01-01"
            )
            if final_date >= cutoff:
                recent.append(event)
            else:
                event["archive_year"] = final_date[:4]
                archived.append(event)
        collections["previous"] = recent
        collections["archived"] = archived

    return collections


def render_build_data() -> dict:
    policy = load_event_policy()
    build_now = _resolve_build_now()
    import json as _json
    all_data = {
        "site": _json.load(open("src/data/site.json", encoding="utf-8")),
        "home": _json.load(open("src/data/home.json", encoding="utf-8")),
        "about": _json.load(open("src/data/about.json", encoding="utf-8")),
        "give": _json.load(open("src/data/give.json", encoding="utf-8")),
        "ministries": _json.load(open("src/data/ministries.json", encoding="utf-8")),
        "programmes": _json.load(open("src/data/programmes.json", encoding="utf-8")),
        "sermons": _json.load(open("src/data/sermons.json", encoding="utf-8")),
        "events": _json.load(open("src/data/events.json", encoding="utf-8")),
        "testimonials": _json.load(open("src/data/testimonials.json", encoding="utf-8")),
    }
    collections = compute_event_collections(
        all_data["events"]["events"], policy, build_now
    )
    return {
        "site": all_data["site"],
        "home": all_data["home"],
        "about": all_data["about"],
        "give": all_data["give"],
        "ministries": all_data["ministries"],
        "programmes": all_data["programmes"],
        "sermons": all_data["sermons"],
        "events": all_data["events"],
        "testimonials": all_data["testimonials"],
        "event_policy": policy,
        "upcoming_events": collections["upcoming"],
        "ongoing_events": collections["ongoing"],
        "previous_events": collections["previous"],
        "build_now": build_now.isoformat() if build_now else None,
    }
