import sys
with open('build.py', 'r') as f:
    c = f.read()

insert_after = '    \"testimonials\": load_json(\"testimonials.json\"),\n    '
if insert_after in c:
    new_functions = '''
# ============================================================
# EVENT LIFECYCLE ENGINE (WP2)
# ============================================================

EVENT_POLICY_PATH = DATA_DIR / "event_policy.json"


def load_event_policy() -> dict[str, Any]:
    """Load event policy configuration."""
    if not EVENT_POLICY_PATH.exists():
        return {
            "default_publish_lead_months": 2,
            "archive_look_back_months": None,
            "timezone": "Africa/Kampala",
        }
    with open(EVENT_POLICY_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _resolve_build_now() -> datetime:
    """Resolve the build clock: BUILD_NOW env var or now() in Kampala tz."""
    build_now_str = os.getenv("BUILD_NOW")
    if build_now_str:
        try:
            return datetime.fromisoformat(build_now_str)
        except (ValueError, TypeError):
            pass
    return datetime.now(ZoneInfo("Africa/Kampala"))


def compute_event_status(
    event: dict[str, Any],
    policy: dict[str, Any],
    build_now: datetime | None = None,
) -> dict[str, str]:
    """Compute lifecycle status for a single event."""
    if build_now is None:
        build_now = _resolve_build_now()
    tz = ZoneInfo(policy.get("timezone", "Africa/Kampala"))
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
    if event_date is not None:
        year = event_date.year
        month = event_date.month - lead_months
        while month <= 0:
            month += 12
            year -= 1
        month_days = [31, 29 if (year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)) else 28, 31, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        day = min(event_date.day, month_days[month - 1])
        publish_from = date(year, month, day)
    else:
        publish_from = None
    if not event_date:
        temporal = "Previous"
    elif editorial in ("draft", "rejected") or admin_state in ("cancelled", "postponed"):
        temporal = "Previous"
    elif publish_from and build_now < publish_from:
        temporal = "Scheduled"
    elif publish_from and build_now >= publish_from:
        temporal = "Upcoming"
    elif event_date >= date.today() and event_date <= end_date:
        temporal = "Ongoing"
    else:
        temporal = "Previous"
    is_visible = (
        editorial == "approved"
        and admin_state == "scheduled"
        and temporal in ("Upcoming", "Ongoing")
    )
    return {
        "editorial": editorial,
        "administrative": admin_state,
        "temporal": temporal,
        "publish_from": publish_from.isoformat() if publish_from else None,
        "is_visible_on_home": is_visible,
    }


def compute_event_collections(
    events: list[dict[str, Any]],
    policy: dict[str, Any],
    build_now: datetime | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Compute Upcoming, Ongoing, and Previous collections."""
    if build_now is None:
        build_now = _resolve_build_now()
    collections: dict[str, list[dict[str, Any]]] = {
        "upcoming": [],
        "ongoing": [],
        "previous": [],
    }
    for event in events:
        if not event.get("published") and editorial != "approved":
            continue
        status = compute_event_status(event, policy, build_now)
        if status["editorial"] in ("draft", "rejected") or status["administrative"] in ("cancelled", "postponed"):
            if status["temporal"] == "Previous" and status["editorial"] == "approved":
                collections["previous"].append(event)
            continue
        if status["temporal"] == "Upcoming":
            collections["upcoming"].append(event)
        elif status["temporal"] == "Ongoing":
            collections["ongoing"].append(event)
        elif status["temporal"] == "Previous":
            collections["previous"].append(event)
    collections["upcoming"].sort(key=lambda e: e.get("date", "9999-12-31"))
    collections["ongoing"].sort(
        key=lambda e: e.get("start_time", "23:59") if e.get("start_time") else "00:00"
    )
    collections["previous"].sort(key=lambda e: e.get("end_date", "1970-01-01"), reverse=True)
    return collections


def render_build_data() -> dict[str, Any]:
    """Prepare data for Jinja rendering with event lifecycle filtering."""
    policy = load_event_policy()
    build_now = _resolve_build_now()
    all_data = load_all_data()
    events = all_data.get("events", {}).get("events", [])
    live_events = [
        e for e in events if e.get("source_year", 0) != 2026 or e.get("published")
    ]
    collections = compute_event_collections(live_events, policy, build_now)
    return {
        "site": all_data.get("site", {}),
        "home": all_data.get("home", {}),
        "about": all_data.get("about", {}),
        "give": all_data.get("give", {}),
        "ministries": all_data.get("ministries", {}),
        "programmes": all_data.get("programmes", {}),
        "sermons": all_data.get("sermons", {}),
        "events": all_data.get("events", {}),
        "testimonials": all_data.get("testimonials", {}),
        "event_policy": policy,
        "upcoming_events": collections["upcoming"],
        "ongoing_events": collections["ongoing"],
        "previous_events": collections["previous"],
        "build_now": build_now.isoformat() if build_now else None,
    }
'''
    c = c.replace(insert_after, insert_after + new_functions)
    with open('build.py', 'w') as f:
        f.write(c)
    print('Functions inserted successfully')
else:
    print('Insertion point not found')
