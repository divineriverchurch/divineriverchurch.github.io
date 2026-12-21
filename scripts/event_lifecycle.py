
from __future__ import annotations

import json
import os
from datetime import date, datetime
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


def compute_event_status(event, policy, build_now=None):
    build_date = _resolve_build_date(build_now)
    lead_months = policy.get("default_publish_lead_months", 2)
    published = event.get("published", False)
    editorial = event.get("editorial", "draft" if not published else "approved")
    admin_state = event.get("admin_state", "scheduled" if published else "draft")
    event_date_str = event.get("date")
    end_date_str = event.get("end_date")
    if event_date_str:
        try:
            event_date = date.fromisoformat(event_date_str)
            end_date = date.fromisoformat(end_date_str) if end_date_str else event_date
        except (ValueError, TypeError):
            event_date = None
            end_date = None
    else:
        event_date = None
        end_date = None
    per_event_publish_from = event.get("publish_from")
    if per_event_publish_from:
        try:
            publish_from = date.fromisoformat(per_event_publish_from)
        except (ValueError, TypeError):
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
        session_progress = compute_session_progress(
            event,
            _resolve_build_datetime(build_now),
        )

    if editorial in ("draft", "rejected") or admin_state in ("cancelled", "postponed"):
        temporal = "Previous"
    elif has_sessions:
        session_state = session_progress["state"]
        if session_state == "after":
            temporal = "Previous"
        elif session_state in ("in_session", "between"):
            temporal = "Ongoing"
        elif publish_from and build_date < publish_from:
            temporal = "Scheduled"
        else:
            temporal = "Upcoming"
    elif not event_date:
        temporal = "Previous"
    elif end_date and end_date < build_date:
        temporal = "Previous"
    elif event_date < build_date <= end_date:
        temporal = "Ongoing"
    elif publish_from and build_date < publish_from:
        temporal = "Scheduled"
    elif publish_from and build_date >= publish_from:
        temporal = "Upcoming"
    elif event_date < build_date <= end_date:
        temporal = "Ongoing"
    else:
        temporal = "Previous"
    is_visible = editorial == "approved" and admin_state == "scheduled" and temporal in ("Upcoming", "Ongoing")
    return {
        "editorial": editorial,
        "administrative": admin_state,
        "temporal": temporal,
        "publish_from": publish_from.isoformat() if publish_from else None,
        "is_visible_on_home": is_visible,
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
        if event.get("source_year") == 2026:
            continue
        enriched = enrich_event_for_display(event, policy, build_now)
        status = enriched["event_status"]
        if status["editorial"] in ("draft", "rejected") or status["administrative"] in ("cancelled", "postponed"):
            continue
        if status["temporal"] == "Upcoming":
            collections["upcoming"].append(enriched)
        elif status["temporal"] == "Ongoing":
            collections["ongoing"].append(enriched)
        elif status["temporal"] == "Previous":
            collections["previous"].append(enriched)
    collections["upcoming"].sort(key=lambda e: e.get("date", "9999-12-31"))
    collections["ongoing"].sort(key=lambda e: e.get("start_time", "23:59") if e.get("start_time") else "00:00")
    collections["previous"].sort(
        key=lambda e: e.get("end_date") or e.get("date") or "1970-01-01",
        reverse=True,
    )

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
    live_events = [e for e in all_data["events"]["events"] if e.get("source_year", 0) != 2026 or e.get("published")]
    collections = compute_event_collections(live_events, policy, build_now)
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
