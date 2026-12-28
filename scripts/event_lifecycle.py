
from __future__ import annotations

import json
import os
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
        "pending_review",
        "rejected",
        "withheld",
        "cancelled",
        "canceled",
        "postponed",
        "test",
    }
)


def _normalise_state(value: Any) -> str | None:
    if value is None:
        return None
    normalised = "_".join(
        str(value).strip().lower().replace("-", " ").split()
    )
    return normalised or None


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
    _month_days = [31, 29 if (year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)) else 28,
                   31, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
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


def compute_event_status(event, policy, build_now=None):
    tz = ZoneInfo("Africa/Kampala")
    build_dt = _resolve_build_datetime(build_now)
    build_date = build_dt.date()
    lead_months = policy.get("default_publish_lead_months", 2)
    published = event.get("published", False)

    editorial = _normalise_state(event.get("editorial"))
    if editorial is None:
        editorial = "approved" if published is True else "draft"
    admin_state = _normalise_state(event.get("admin_state"))
    if admin_state is None:
        admin_state = "scheduled" if published is True else "draft"
    record_state = _normalise_state(event.get("status"))
    if record_state in DISALLOWED_STATES:
        editorial = record_state

    event_date_str = event.get("date")
    try:
        event_date = date.fromisoformat(event_date_str) if event_date_str else None
    except (TypeError, ValueError):
        event_date = None

    per_event_publish_from = event.get("publish_from")
    if per_event_publish_from:
        try:
            publish_from = date.fromisoformat(per_event_publish_from)
        except (TypeError, ValueError):
            publish_from = None
    elif event_date is not None:
        year = event_date.year
        month = event_date.month - lead_months
        while month <= 0:
            month += 12
            year -= 1
        publish_from = date(year, month, _clamp_day_to_month(event_date.day, month, year))
    else:
        publish_from = None

    has_sessions = bool(event.get("sessions"))
    session_progress = None
    if has_sessions:
        validate_event_sessions(event)
        session_progress = compute_session_progress(event, build_dt)

    start_dt, end_dt, has_times = _event_bounds(event, tz)
    is_fixture = is_test_fixture_event(event)
    is_eligible = (
        editorial == "approved"
        and admin_state == "scheduled"
        and not is_fixture
        and start_dt is not None
        and end_dt is not None
    )

    if not is_eligible:
        temporal = "Excluded"
    elif build_dt >= end_dt:
        temporal = "Previous"
    elif build_dt >= start_dt:
        temporal = "Ongoing"
    elif publish_from and build_date < publish_from:
        temporal = "Scheduled"
    else:
        temporal = "Upcoming"

    is_visible = is_eligible and temporal in ("Upcoming", "Ongoing")
    return {
        "editorial": editorial,
        "administrative": admin_state,
        "temporal": temporal,
        "publish_from": publish_from.isoformat() if publish_from else None,
        "is_visible_on_home": is_visible,
        "is_public_eligible": is_eligible,
        "is_test_fixture": is_fixture,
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


def enrich_event_for_display(event, policy, build_now=None):
    status = compute_event_status(event, policy, build_now)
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
        enriched = enrich_event_for_display(event, policy, build_now)
        status = enriched["event_status"]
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
