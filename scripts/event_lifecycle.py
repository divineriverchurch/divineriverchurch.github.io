
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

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
    return _resolve_build_now().date()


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
    if editorial in ("draft", "rejected") or admin_state in ("cancelled", "postponed"):
        temporal = "Previous"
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
    elif event_date <= build_date <= end_date:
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
    }


def _resolve_look_back_months(policy: dict[str, Any]):
    decisions = policy.get("decisions", {})
    if isinstance(decisions, dict):
        dec_01 = decisions.get("DEC-01")
        if isinstance(dec_01, dict):
            return dec_01.get("archive_look_back_months")
    return policy.get("archive_look_back_months")


def compute_event_collections(events, policy, build_now=None):
    build_date = _resolve_build_date(build_now)
    look_back_months = _resolve_look_back_months(policy)
    collections = {"upcoming": [], "ongoing": [], "previous": []}
    for event in events:
        if event.get("source_year") == 2026:
            continue
        status = compute_event_status(event, policy, build_now)
        if status["editorial"] in ("draft", "rejected") or status["administrative"] in ("cancelled", "postponed"):
            continue
        if status["temporal"] == "Upcoming":
            collections["upcoming"].append(event)
        elif status["temporal"] == "Ongoing":
            collections["ongoing"].append(event)
        elif status["temporal"] == "Previous":
            collections["previous"].append(event)
    collections["upcoming"].sort(key=lambda e: e.get("date", "9999-12-31"))
    collections["ongoing"].sort(key=lambda e: e.get("start_time", "23:59") if e.get("start_time") else "00:00")
    if isinstance(look_back_months, int) and look_back_months > 0:
        cutoff = build_date - timedelta(days=look_back_months * 31)
        collections["previous"] = [
            event
            for event in collections["previous"]
            if (event.get("end_date") or event.get("date") or "1970-01-01") >= cutoff.isoformat()
        ]
    collections["previous"].sort(key=lambda e: e.get("end_date", "1970-01-01"), reverse=True)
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
