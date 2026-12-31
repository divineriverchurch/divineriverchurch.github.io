from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape

from scripts.event_lifecycle import (
    _resolve_build_now,
    compute_event_collections,
    compute_event_status,
    enrich_event_for_display,
    evaluate_event_lifecycle,
)
from scripts.event_sessions import (
    SessionError,
    format_session_label,
    validate_event_sessions,
)
from scripts.event_videos import (
    EventVideoError,
    published_videos_by_event,
    validate_event_videos,
)
from scripts.programmes_recurrence import (
    WEEKDAYS,
    RecurrenceError,
    describe_recurrence,
    detect_schedule_overlaps,
    get_programme_visibility,
    next_occurrences,
    occurrence_to_template_dict,
    validate_programme_recurrence,
)


# ============================================================
# PATHS
# ============================================================

PROJECT_ROOT = Path(__file__).resolve().parent

SRC_DIR = PROJECT_ROOT / "src"
TEMPLATES_DIR = SRC_DIR / "templates"
COMPONENTS_DIR = SRC_DIR / "components"
DATA_DIR = SRC_DIR / "data"
ASSETS_DIR = SRC_DIR / "assets"
DEFAULT_SHARE_IMAGE = "assets/images/branding/og-share.jpg"
DEFAULT_SHARE_IMAGE_ALT = (
    "Divine River Church choir gathered for worship"
)
ROOT_FAVICON_ASSET = "assets/images/branding/favicon.ico"

DIST_DIR = PROJECT_ROOT / "dist"


# ============================================================
# PAGE CONFIGURATION
# ============================================================

PAGES = [
    {
        "name": "Home",
        "slug": "",
        "template": "index.html",
    },
    {
        "name": "About",
        "slug": "about",
        "template": "about.html",
    },
    {
        "name": "Ministries",
        "slug": "ministries",
        "template": "ministries.html",
    },
    {
        "name": "Sermons",
        "slug": "sermons",
        "template": "sermons.html",
    },
    {
        "name": "Programmes",
        "slug": "programmes",
        "template": "programmes.html",
    },
    {
        "name": "Events",
        "slug": "events",
        "template": "events.html",
    },
    {
        "name": "Give",
        "slug": "give",
        "template": "give.html",
    },
    {
        "name": "Contact",
        "slug": "contact",
        "template": "contact.html",
    },
]

THANKSGIVING_PHOTO_FILENAMES = (
    "1V2A3952.jpg",
    "1V2A3459.jpg",
    "1V2A3912.jpg",
    "1V2A3416.jpg",
    "1V2A3539.jpg",
    "1V2A3654.jpg",
    "1V2A3616.jpg",
    "1V2A3554.jpg",
    "1V2A3783.jpg",
    "1V2A3991.jpg",
    "1V2A4088.jpg",
)

THANKSGIVING_REQUIRED_PLACEMENTS = {
    "1V2A3952.jpg": frozenset(("home",)),
    "1V2A3459.jpg": frozenset(("home", "about")),
    "1V2A3912.jpg": frozenset(("home",)),
    "1V2A3416.jpg": frozenset(("home",)),
    "1V2A3539.jpg": frozenset(("home",)),
    "1V2A3654.jpg": frozenset(("home",)),
    "1V2A3616.jpg": frozenset(("home", "ministries")),
    "1V2A3554.jpg": frozenset(("home", "ministries")),
    "1V2A3783.jpg": frozenset(("home", "sermons")),
    "1V2A3991.jpg": frozenset(("home",)),
    "1V2A4088.jpg": frozenset(("home",)),
}

THANKSGIVING_ALLOWED_PLACEMENTS = frozenset(
    ("home", "about", "ministries", "sermons")
)

THANKSGIVING_GALLERY_PAGES = (
    "home",
    "about",
    "ministries",
    "sermons",
)

THANKSGIVING_ASSET_DIRECTORY = "images/thanksgiving"


# ============================================================
# VALIDATION
# ============================================================

class BuildValidationError(Exception):
    """Raised when source content is unsafe or invalid to build."""


warnings: list[str] = []


def warn(message: str) -> None:
    warnings.append(message)


def fail(message: str) -> None:
    raise BuildValidationError(message)


PRIVATE_ARTIFACT_SUFFIXES = (
    ".sqlite",
    ".sqlite3",
    ".db",
    ".db-wal",
    ".db-shm",
    "-wal",
    "-shm",
)


def validate_no_private_artifacts(root: Path, label: str) -> None:
    if not root.exists():
        return
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        name = path.name.lower()
        if (
            name.endswith(PRIVATE_ARTIFACT_SUFFIXES)
            or name == ".env"
            or "admin-drafts" in path.parts
            or "admin_data" in path.parts
        ):
            fail(
                f"{label} contains private admin artifact: "
                f"{path.relative_to(root)}"
            )


# ============================================================
# ASSET CACHE BUSTING
# ============================================================

def _normalise_asset_relative_path(relative_path: str | Path) -> str:
    value = str(relative_path).strip().replace("\\", "/")

    if value.startswith("/"):
        value = value.lstrip("/")

    if value.startswith("assets/"):
        value = value[len("assets/"):]

    if not value:
        fail("Asset path must not be empty.")

    candidate = (ASSETS_DIR / value).resolve()
    assets_root = ASSETS_DIR.resolve()

    try:
        relative = candidate.relative_to(assets_root)
    except ValueError:
        fail(f"Asset path escapes assets directory: {relative_path}")

    if not candidate.is_file():
        fail(f"Asset file not found: {candidate}")

    return relative.as_posix()


def asset_hash(relative_path: str | Path) -> str:
    relative = _normalise_asset_relative_path(relative_path)
    path = ASSETS_DIR / relative

    digest = hashlib.sha256()

    with path.open("rb") as asset_file:
        for chunk in iter(lambda: asset_file.read(65536), b""):
            digest.update(chunk)

    return digest.hexdigest()[:8]


def asset_url(relative_path: str | Path) -> str:
    relative = _normalise_asset_relative_path(relative_path)
    return f"/assets/{relative}?v={asset_hash(relative)}"


def absolute_asset_url(
    base_url: str,
    relative_path: str | Path,
) -> str:
    relative = _normalise_asset_relative_path(relative_path)
    return f"{base_url.rstrip('/')}/assets/{relative}"


# ============================================================
# JSON LOADING
# ============================================================

def load_json(filename: str) -> dict[str, Any]:
    path = DATA_DIR / filename

    if not path.exists():
        fail(f"Required data file does not exist: {path}")

    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)

    except json.JSONDecodeError as exc:
        fail(
            f"Invalid JSON in {filename}: "
            f"line {exc.lineno}, "
            f"column {exc.colno}: "
            f"{exc.msg}"
        )

    if not isinstance(data, dict):
        fail(
            f"{filename} must contain a JSON object "
            f"at the top level."
        )

    return data

# ============================================================
# EVENT POLICY LOADING (WP2)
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



def load_all_data() -> dict[str, dict[str, Any]]:
    return {
        "site": load_json("site.json"),
        "home": load_json("home.json"),
        "about": load_json("about.json"),
        "give": load_json("give.json"),
        "ministries": load_json("ministries.json"),
        "programmes": load_json("programmes.json"),
        "sermons": load_json("sermons.json"),
        "events": load_json("events.json"),
        "event_videos": load_json("event_videos.json"),
        "testimonials": load_json("testimonials.json"),
        "thanksgiving_gallery": load_json("thanksgiving_gallery.json"),
    }


# ============================================================
# GENERIC HELPERS
# ============================================================

def require_list(
    data: dict[str, Any],
    key: str,
    filename: str,
) -> list[Any]:

    if key not in data:
        fail(
            f"{filename} must contain "
            f"top-level key '{key}'."
        )

    value = data[key]

    if not isinstance(value, list):
        fail(
            f"{filename}.{key} must be a list."
        )

    return value


def require_object(
    data: dict[str, Any],
    key: str,
    filename: str,
) -> dict[str, Any]:

    if key not in data:
        fail(
            f"{filename} must contain "
            f"top-level key '{key}'."
        )

    value = data[key]

    if not isinstance(value, dict):
        fail(
            f"{filename}.{key} must be an object."
        )

    return value


def published_only(
    records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Return only explicitly published records.

    A missing 'published' field defaults to unpublished.
    """

    return [
        record
        for record in records
        if isinstance(record, dict)
        and record.get("published") is True
    ]


def check_duplicate_ids(
    records: list[dict[str, Any]],
    collection_name: str,
) -> None:

    seen: set[str] = set()

    for record in records:
        record_id = record.get("id")

        if record_id is None:
            continue

        if (
            not isinstance(record_id, str)
            or not record_id.strip()
        ):
            fail(
                f"{collection_name} contains a record "
                f"with an invalid id."
            )

        if record_id in seen:
            fail(
                f"Duplicate id '{record_id}' found in "
                f"{collection_name}."
            )

        seen.add(record_id)


def require_string(
    record: dict[str, Any],
    field: str,
    description: str,
) -> str:

    value = record.get(field)

    if (
        not isinstance(value, str)
        or not value.strip()
    ):
        fail(
            f"{description} requires a non-empty "
            f"'{field}' value."
        )

    return value


def validate_optional_string_list(
    value: Any,
    description: str,
) -> None:

    if value is None:
        return

    if not isinstance(value, list):
        fail(
            f"{description} must be a list."
        )

    for item in value:
        if (
            not isinstance(item, str)
            or not item.strip()
        ):
            fail(
                f"{description} must contain only "
                f"non-empty strings."
            )

# ============================================================
# DISPLAY DATE HELPERS
# ============================================================

SERMON_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def format_sermon_display_date(
    value: str,
    description: str,
) -> str:
    """
    Convert a canonical YYYY-MM-DD sermon date into the
    human-readable form used by the website.

    Example:
        2026-10-04 -> 4 October 2026

    sermons.json remains the canonical source and is not
    modified by the build process.
    """

    try:
        parsed = datetime.strptime(
            value,
            "%Y-%m-%d",
        )

    except ValueError:
        fail(
            f"{description} must use YYYY-MM-DD format. "
            f"Received: {value!r}"
        )

    month_name = SERMON_MONTH_NAMES[
        parsed.month - 1
    ]

    return (
        f"{parsed.day} "
        f"{month_name} "
        f"{parsed.year}"
    )


def format_time_12h(value: str) -> str | None:
    """Convert a canonical HH:MM time into a compact 12-hour label."""
    try:
        hour, minute = (int(part) for part in value.split(":", 1))
    except (AttributeError, TypeError, ValueError):
        return None

    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None

    suffix = "am" if hour < 12 else "pm"
    display_hour = hour % 12 or 12
    return f"{display_hour}:{minute:02d} {suffix}"

# ============================================================
# SITE.JSON VALIDATION
# ============================================================

def validate_site_data(
    site_data: dict[str, Any],
) -> None:

    site = require_object(
        site_data,
        "site",
        "site.json",
    )

    # --------------------------------------------------------
    # Core global website information
    # --------------------------------------------------------

    if not site.get("name"):
        warn(
            "site.name has not yet been supplied."
        )

    if not site.get("description"):
        warn(
            "site.description has not yet been supplied."
        )

    if not site.get("logo"):
        warn(
            "site.logo has not yet been supplied."
        )

    # --------------------------------------------------------
    # Contact
    # --------------------------------------------------------

    contact = site_data.get(
        "contact",
        {},
    )

    if not isinstance(contact, dict):
        fail(
            "site.json contact must be an object."
        )

    if not contact.get("phone"):
        warn(
            "No official main church telephone supplied."
        )

    if contact.get("phone_label") is not None:
        require_string(
            contact,
            "phone_label",
            "site.json contact",
        )

    phone_whatsapp_enabled = contact.get(
        "phone_whatsapp_enabled"
    )

    if phone_whatsapp_enabled not in (
        None,
        True,
        False,
    ):
        fail(
            "site.json contact.phone_whatsapp_enabled "
            "must be true, false or null."
        )

    if contact.get("whatsapp") is not None:
        require_string(
            contact,
            "whatsapp",
            "site.json contact",
        )

    # If WhatsApp status has not been confirmed at all,
    # keep the warning. An explicit false value means the
    # absence of WhatsApp is intentional.
    if (
        not contact.get("whatsapp")
        and phone_whatsapp_enabled is None
    ):
        warn(
            "No official church WhatsApp number supplied."
        )

    if not contact.get("email"):
        warn(
            "No official church email supplied."
        )

    if not contact.get("address"):
        warn(
            "No textual church address supplied."
        )

    # --------------------------------------------------------
    # Service times
    # --------------------------------------------------------

    service_times = site_data.get(
        "service_times",
        [],
    )

    if not isinstance(service_times, list):
        fail(
            "site.json service_times must be a list."
        )

    service_dicts = [
        item
        for item in service_times
        if isinstance(item, dict)
    ]

    check_duplicate_ids(
        service_dicts,
        "site.json service_times",
    )

    for service in published_only(
        service_dicts
    ):

        service_id = require_string(
            service,
            "id",
            "Published service time",
        )

        require_string(
            service,
            "name",
            f"Service '{service_id}'",
        )

        require_string(
            service,
            "day",
            f"Service '{service_id}'",
        )

        if not (
            service.get("display_time")
            or (
                service.get("start_time")
                and service.get("end_time")
            )
        ):
            fail(
                f"Published service '{service_id}' "
                f"requires display_time or "
                f"start/end times."
            )

    # --------------------------------------------------------
    # Location
    # --------------------------------------------------------

    location = site_data.get(
        "location",
        {},
    )

    if not isinstance(location, dict):
        fail(
            "site.json location must be an object."
        )

    if not location.get(
        "google_maps_url"
    ):
        warn(
            "Google Maps URL has not yet been supplied."
        )

    # --------------------------------------------------------
    # Social links
    # --------------------------------------------------------

    social_links = site_data.get(
        "social_links",
        [],
    )

    if not isinstance(social_links, list):
        fail(
            "site.json social_links must be a list."
        )

    social_link_dicts = [
        item
        for item in social_links
        if isinstance(item, dict)
    ]

    for link in published_only(
        social_link_dicts
    ):

        require_string(
            link,
            "platform",
            "Published social link",
        )

        require_string(
            link,
            "url",
            (
                "Social link "
                f"'{link.get('platform', 'unknown')}'"
            ),
        )

    # --------------------------------------------------------
    # Livestream
    # --------------------------------------------------------

    livestream = site_data.get(
        "livestream",
        {},
    )

    if not isinstance(livestream, dict):
        fail(
            "site.json livestream must be an object."
        )

    if (
        livestream.get("published") is True
        and not livestream.get(
            "youtube_live_url"
        )
    ):
        warn(
            "Livestream is published but "
            "youtube_live_url is empty."
        )


# ============================================================
# GIVE.JSON VALIDATION
# ============================================================

def validate_give_data(
    give_data: dict[str, Any],
) -> None:

    giving = require_object(
        give_data,
        "giving",
        "give.json",
    )

    # --------------------------------------------------------
    # Introduction
    # --------------------------------------------------------

    if giving.get("introduction") is not None:
        require_string(
            giving,
            "introduction",
            "give.json giving",
        )

    # --------------------------------------------------------
    # Mobile money / direct giving methods
    # --------------------------------------------------------

    giving_methods = giving.get(
        "methods",
        [],
    )

    if not isinstance(giving_methods, list):
        fail(
            "give.json giving.methods must be a list."
        )

    giving_method_dicts = [
        item
        for item in giving_methods
        if isinstance(item, dict)
    ]

    check_duplicate_ids(
        giving_method_dicts,
        "give.json giving methods",
    )

    for method in published_only(
        giving_method_dicts
    ):

        method_id = require_string(
            method,
            "id",
            "Published giving method",
        )

        require_string(
            method,
            "name",
            f"Published giving method '{method_id}'",
        )

        require_string(
            method,
            "type",
            f"Published giving method '{method_id}'",
        )

        require_string(
            method,
            "merchant_code",
            f"Published giving method '{method_id}'",
        )

        require_string(
            method,
            "recipient",
            f"Published giving method '{method_id}'",
        )

        require_string(
            method,
            "ussd_code",
            f"Published giving method '{method_id}'",
        )

        if method.get(
            "how_to_give_title"
        ) is not None:
            require_string(
                method,
                "how_to_give_title",
                (
                    "Published giving method "
                    f"'{method_id}'"
                ),
            )

        instructions = method.get(
            "instructions",
            [],
        )

        if (
            not isinstance(instructions, list)
            or not instructions
        ):
            fail(
                "Published giving method "
                f"'{method_id}' requires a non-empty "
                "'instructions' list."
            )

        validate_optional_string_list(
            instructions,
            (
                "Published giving method "
                f"'{method_id}' instructions"
            ),
        )

    # --------------------------------------------------------
    # Bank accounts
    # --------------------------------------------------------

    bank_accounts = giving.get(
        "bank_accounts",
        [],
    )

    if not isinstance(bank_accounts, list):
        fail(
            "give.json giving.bank_accounts "
            "must be a list."
        )

    bank_account_dicts = [
        item
        for item in bank_accounts
        if isinstance(item, dict)
    ]

    check_duplicate_ids(
        bank_account_dicts,
        "give.json bank accounts",
    )

    for bank in published_only(
        bank_account_dicts
    ):

        bank_id = require_string(
            bank,
            "id",
            "Published bank account",
        )

        require_string(
            bank,
            "name",
            f"Bank account '{bank_id}'",
        )

        require_string(
            bank,
            "type",
            f"Bank account '{bank_id}'",
        )

        require_string(
            bank,
            "bank_name",
            f"Bank account '{bank_id}'",
        )

        require_string(
            bank,
            "account_name",
            f"Bank account '{bank_id}'",
        )

        require_string(
            bank,
            "account_number",
            f"Bank account '{bank_id}'",
        )

        # ----------------------------------------------------
        # Transfer options
        # ----------------------------------------------------

        transfer_options = bank.get(
            "transfer_options"
        )

        if not isinstance(
            transfer_options,
            dict,
        ):
            fail(
                f"Bank account '{bank_id}' requires "
                "a transfer_options object."
            )

        require_string(
            transfer_options,
            "expand_label",
            (
                f"Bank account '{bank_id}' "
                "transfer options"
            ),
        )

        require_string(
            transfer_options,
            "collapse_label",
            (
                f"Bank account '{bank_id}' "
                "transfer options"
            ),
        )

        show_progress = transfer_options.get(
            "show_progress"
        )

        if show_progress not in (
            True,
            False,
        ):
            fail(
                f"Bank account '{bank_id}' "
                "transfer_options.show_progress "
                "must be true or false."
            )

        routes = transfer_options.get(
            "routes",
            [],
        )

        if (
            not isinstance(routes, list)
            or not routes
        ):
            fail(
                f"Bank account '{bank_id}' requires "
                "at least one transfer route."
            )

        route_dicts = [
            item
            for item in routes
            if isinstance(item, dict)
        ]

        if len(route_dicts) != len(routes):
            fail(
                f"Bank account '{bank_id}' "
                "transfer routes must all be objects."
            )

        check_duplicate_ids(
            route_dicts,
            (
                f"give.json bank account "
                f"'{bank_id}' transfer routes"
            ),
        )

        route_ids: set[str] = set()

        for route in route_dicts:

            route_id = require_string(
                route,
                "id",
                (
                    f"Bank account '{bank_id}' "
                    "transfer route"
                ),
            )

            route_ids.add(route_id)

            require_string(
                route,
                "name",
                (
                    f"Transfer route "
                    f"'{route_id}'"
                ),
            )

            if route.get(
                "how_to_give_title"
            ) is not None:
                require_string(
                    route,
                    "how_to_give_title",
                    (
                        f"Transfer route "
                        f"'{route_id}'"
                    ),
                )

            instructions = route.get(
                "instructions",
                [],
            )

            if (
                not isinstance(instructions, list)
                or not instructions
            ):
                fail(
                    f"Transfer route '{route_id}' "
                    "requires a non-empty "
                    "'instructions' list."
                )

            validate_optional_string_list(
                instructions,
                (
                    f"Transfer route "
                    f"'{route_id}' instructions"
                ),
            )

            navigation = route.get(
                "navigation"
            )

            if not isinstance(
                navigation,
                dict,
            ):
                fail(
                    f"Transfer route '{route_id}' "
                    "requires a navigation object."
                )

            for direction in (
                "previous",
                "next",
            ):

                nav_item = navigation.get(
                    direction
                )

                if nav_item is None:
                    continue

                if not isinstance(
                    nav_item,
                    dict,
                ):
                    fail(
                        f"Transfer route '{route_id}' "
                        f"navigation.{direction} "
                        "must be an object or null."
                    )

                require_string(
                    nav_item,
                    "route_id",
                    (
                        f"Transfer route "
                        f"'{route_id}' "
                        f"navigation.{direction}"
                    ),
                )

                require_string(
                    nav_item,
                    "label",
                    (
                        f"Transfer route "
                        f"'{route_id}' "
                        f"navigation.{direction}"
                    ),
                )

        # ----------------------------------------------------
        # Confirm navigation targets exist
        # ----------------------------------------------------

        for route in route_dicts:

            route_id = route["id"]

            navigation = route.get(
                "navigation",
                {},
            )

            for direction in (
                "previous",
                "next",
            ):

                nav_item = navigation.get(
                    direction
                )

                if nav_item is None:
                    continue

                target_route_id = nav_item.get(
                    "route_id"
                )

                if target_route_id not in route_ids:
                    fail(
                        f"Transfer route '{route_id}' "
                        f"navigation.{direction} "
                        f"references unknown route "
                        f"'{target_route_id}'."
                    )

    # --------------------------------------------------------
    # At least one approved giving option
    # --------------------------------------------------------

    if (
        not giving_method_dicts
        and not bank_account_dicts
    ):
        warn(
            "No giving methods or bank accounts "
            "have yet been supplied."
        )

    # --------------------------------------------------------
    # Safety
    # --------------------------------------------------------

    safety = giving.get(
        "safety",
        [],
    )

    if not isinstance(safety, list):
        fail(
            "give.json giving.safety must be a list."
        )

    validate_optional_string_list(
        safety,
        "give.json giving.safety",
    )

    # --------------------------------------------------------
    # Giving enquiries
    # --------------------------------------------------------

    if giving.get(
        "enquiry_contact"
    ) is not None:
        require_string(
            giving,
            "enquiry_contact",
            "give.json giving",
        )


# ============================================================
# HOME.JSON VALIDATION
# ============================================================

def validate_home_data(
    home_data: dict[str, Any],
) -> None:

    home = require_object(
        home_data,
        "home",
        "home.json",
    )

    expected_sections = [
        "hero",
        "vision_mission",
        "services",
        "sermons",
        "livestream",
        "events",
        "giving",
        "visit",
        "social",
    ]

    for section_name in expected_sections:

        section = home.get(
            section_name
        )

        if not isinstance(
            section,
            dict,
        ):
            fail(
                f"home.json home.{section_name} "
                f"must be an object."
            )

        published = section.get(
            "published"
        )

        if published not in (
            True,
            False,
        ):
            fail(
                f"home.json home.{section_name}."
                f"published must be true or false."
            )

    # --------------------------------------------------------
    # Optional action validation
    # --------------------------------------------------------

    sections_with_actions = [
        "hero",
        "sermons",
        "events",
        "giving",
        "visit",
    ]

    for section_name in sections_with_actions:

        section = home.get(
            section_name,
            {},
        )

        action = (
            section.get("primary_action")
            if section_name == "hero"
            else section.get("action")
        )

        if action is None:
            continue

        if not isinstance(action, dict):
            fail(
                f"home.json home.{section_name} "
                f"action must be an object."
            )

        if action.get("label") is not None:
            require_string(
                action,
                "label",
                (
                    f"home.json "
                    f"home.{section_name} action"
                ),
            )


# ============================================================
# ABOUT.JSON VALIDATION
# ============================================================

def validate_about_data(
    about_data: dict[str, Any],
) -> None:

    about = require_object(
        about_data,
        "about",
        "about.json",
    )

    # --------------------------------------------------------
    # Vision
    # --------------------------------------------------------

    vision = about.get(
        "vision"
    )

    if not isinstance(vision, dict):
        fail(
            "about.json about.vision must be an object."
        )

    require_string(
        vision,
        "title",
        "About vision",
    )

    require_string(
        vision,
        "text",
        "About vision",
    )

    validate_optional_string_list(
    vision.get(
        "scriptures",
        [],
        ),
        "about.json about.vision.scriptures",
    )

    # --------------------------------------------------------
    # Mission
    # --------------------------------------------------------

    mission = about.get(
        "mission"
    )

    if not isinstance(mission, dict):
        fail(
            "about.json about.mission must be an object."
        )

    require_string(
        mission,
        "title",
        "About mission",
    )

    require_string(
        mission,
        "text",
        "About mission",
    )

    validate_optional_string_list(
        mission.get(
            "scriptures",
            [],
        ),
        "about.json about.mission.scriptures",
    )

    # --------------------------------------------------------
    # History
    # --------------------------------------------------------

    history = about.get(
        "history"
    )

    if not isinstance(history, dict):
        fail(
            "about.json about.history must be an object."
        )

    require_string(
        history,
        "title",
        "About history",
    )

    require_string(
        history,
        "text",
        "About history",
    )

    # --------------------------------------------------------
    # Statement of faith
    # --------------------------------------------------------

    statement_of_faith = about.get(
        "statement_of_faith"
    )

    if not isinstance(
        statement_of_faith,
        dict,
    ):
        fail(
            "about.json about.statement_of_faith "
            "must be an object."
        )

    require_string(
        statement_of_faith,
        "eyebrow",
        "Statement of faith",
    )

    require_string(
        statement_of_faith,
        "title",
        "Statement of faith",
    )

    require_string(
        statement_of_faith,
        "text",
        "Statement of faith",
    )

    # --------------------------------------------------------
    # Teams section headings
    # --------------------------------------------------------

    teams_section = about.get(
        "teams_section"
    )

    if not isinstance(
        teams_section,
        dict,
    ):
        fail(
            "about.json about.teams_section "
            "must be an object."
        )

    require_string(
        teams_section,
        "eyebrow",
        "About teams section",
    )

    require_string(
        teams_section,
        "title",
        "About teams section",
    )

    # --------------------------------------------------------
    # Values
    # --------------------------------------------------------

    values = about.get(
        "values",
        [],
    )

    if not isinstance(values, list):
        fail(
            "about.json about.values must be a list."
        )

    # --------------------------------------------------------
    # Leadership
    # --------------------------------------------------------

    leadership = about_data.get(
        "leadership",
        [],
    )

    if not isinstance(leadership, list):
        fail(
            "about.json leadership must be a list."
        )

    leadership_dicts = [
        item
        for item in leadership
        if isinstance(item, dict)
    ]

    check_duplicate_ids(
        leadership_dicts,
        "about.json leadership",
    )

    for leader in published_only(
        leadership_dicts
    ):

        require_string(
            leader,
            "id",
            "Published leadership record",
        )

        require_string(
            leader,
            "name",
            "Published leadership record",
        )

    # --------------------------------------------------------
    # Teams
    # --------------------------------------------------------

    teams = about_data.get(
        "teams",
        [],
    )

    if not isinstance(teams, list):
        fail(
            "about.json teams must be a list."
        )

    team_dicts = [
        item
        for item in teams
        if isinstance(item, dict)
    ]

    check_duplicate_ids(
        team_dicts,
        "about.json teams",
    )

    for team in published_only(
        team_dicts
    ):

        team_id = require_string(
            team,
            "id",
            "Published team",
        )

        require_string(
            team,
            "name",
            f"Published team '{team_id}'",
        )

        require_string(
            team,
            "description",
            f"Published team '{team_id}'",
        )

    # --------------------------------------------------------
    # Branches
    # --------------------------------------------------------

    branches = about_data.get(
        "branches",
        [],
    )

    if not isinstance(branches, list):
        fail(
            "about.json branches must be a list."
        )


# ============================================================
# MINISTRIES.JSON VALIDATION
# ============================================================

def validate_ministries(
    data: dict[str, Any],
) -> None:

    ministries = require_list(
        data,
        "ministries",
        "ministries.json",
    )

    records = [
        item
        for item in ministries
        if isinstance(item, dict)
    ]

    check_duplicate_ids(
        records,
        "ministries.json",
    )

    if not records:
        warn(
            "ministries.json currently contains "
            "no ministries."
        )

    for ministry in published_only(
        records
    ):

        ministry_id = require_string(
            ministry,
            "id",
            "Published ministry",
        )

        require_string(
            ministry,
            "name",
            f"Published ministry '{ministry_id}'",
        )

        require_string(
            ministry,
            "summary",
            f"Published ministry '{ministry_id}'",
        )

        require_string(
            ministry,
            "details",
            f"Published ministry '{ministry_id}'",
        )

        scriptures = ministry.get(
            "scriptures",
            [],
        )

        validate_optional_string_list(
            scriptures,
            (
                f"Ministry '{ministry_id}' "
                "scriptures"
            ),
        )


# ============================================================
# PROGRAMMES.JSON VALIDATION
# ============================================================

def validate_programmes(
    data: dict[str, Any],
) -> None:

    programmes = require_list(
        data,
        "programmes",
        "programmes.json",
    )

    records = [
        item
        for item in programmes
        if isinstance(item, dict)
    ]

    check_duplicate_ids(
        records,
        "programmes.json",
    )

    if not records:
        warn(
            "programmes.json currently contains "
            "no programmes."
        )

    for programme in published_only(
        records
    ):

        programme_id = require_string(
            programme,
            "id",
            "Published programme",
        )

        require_string(
            programme,
            "name",
            f"Programme '{programme_id}'",
        )

        require_string(
            programme,
            "day",
            f"Programme '{programme_id}'",
        )

        if not (
            programme.get("display_time")
            or (
                programme.get("start_time")
                and programme.get("end_time")
            )
        ):
            fail(
                f"Published programme "
                f"'{programme_id}' requires "
                f"display_time or start/end times."
            )

        try:
            validate_programme_recurrence(programme)
        except RecurrenceError as exc:
            fail(
                f"Programme '{programme_id}' has invalid recurrence: {exc}"
            )


# ============================================================
# SERMONS.JSON VALIDATION
# ============================================================

def validate_sermons(
    data: dict[str, Any],
) -> None:

    sermons = require_list(
        data,
        "sermons",
        "sermons.json",
    )

    records = [
        item
        for item in sermons
        if isinstance(item, dict)
    ]

    check_duplicate_ids(
        records,
        "sermons.json",
    )

    if not records:
        warn(
            "sermons.json currently contains "
            "no sermons."
        )

    for sermon in published_only(
        records
    ):

        sermon_id = require_string(
            sermon,
            "id",
            "Published sermon",
        )

        require_string(
            sermon,
            "title",
            f"Sermon '{sermon_id}'",
        )

        sermon_date = require_string(
            sermon,
            "date",
            f"Sermon '{sermon_id}'",
        )

        # Confirm that the canonical YouTube date can be
        # converted into the website display format.
        format_sermon_display_date(
            sermon_date,
            f"Sermon '{sermon_id}' date",
        )

        require_string(
            sermon,
            "thumbnail",
            f"Sermon '{sermon_id}'",
        )

        require_string(
            sermon,
            "duration_display",
            f"Sermon '{sermon_id}'",
        )

        if not (
            sermon.get("youtube_id")
            or sermon.get("youtube_url")
        ):
            fail(
                f"Published sermon "
                f"'{sermon_id}' requires "
                f"youtube_id or youtube_url."
            )


# ============================================================
# EVENTS.JSON VALIDATION
# ============================================================

def report_event_lifecycle_diagnostics(
    records: list[dict[str, Any]],
    policy: dict[str, Any] | None = None,
    build_now: Any = None,
) -> None:
    if policy is None:
        policy = load_event_policy()
    if build_now is None:
        build_now = _resolve_build_now()
    for event in records:
        if not isinstance(event, dict):
            continue
        event_id = event.get("id") or "unknown"
        try:
            status = evaluate_event_lifecycle(event, policy, build_now)
        except SessionError as exc:
            message = f"Event '{event_id}' lifecycle: invalid sessions: {exc}"
            if message not in warnings:
                warn(message)
            continue
        if not status.get("validation_errors") and event.get("published") is not True:
            continue
        for diagnostic in status.get("diagnostics") or []:
            message = f"Event '{event_id}' lifecycle: {diagnostic}"
            if message not in warnings:
                warn(message)


def validate_events(
    data: dict[str, Any],
) -> None:

    events = require_list(
        data,
        "events",
        "events.json",
    )

    records = [
        item
        for item in events
        if isinstance(item, dict)
    ]

    check_duplicate_ids(
        records,
        "events.json",
    )

    if not records:
        warn(
            "events.json currently contains "
            "no events."
        )

    for event in records:
        if (
            "countdown_enabled" in event
            and not isinstance(event["countdown_enabled"], bool)
        ):
            event_id = event.get("id", "unknown")
            fail(
                f"Event '{event_id}' countdown_enabled must be a boolean."
            )

    report_event_lifecycle_diagnostics(records)

    for event in published_only(
        records
    ):

        event_id = require_string(
            event,
            "id",
            "Published event",
        )

        # ----------------------------------------------------
        # Core event information
        # ----------------------------------------------------

        if not event.get("title"):
            event["title"] = event.get("activity") or "Church Event"

        require_string(
            event,
            "title",
            f"Event '{event_id}'",
        )

        require_string(
            event,
            "date",
            f"Event '{event_id}'",
        )

        for optional_field in (
            "summary",
            "display_date",
            "start_time",
            "display_time",
            "venue",
            "venue_short",
            "admission",
        ):
            value = event.get(optional_field)
            if value is None or value == "":
                continue
            require_string(
                event,
                optional_field,
                f"Event '{event_id}'",
            )

        # ----------------------------------------------------
        # Full description (optional)
        # ----------------------------------------------------

        description = event.get(
            "description",
        )

        if description is not None:
            if not isinstance(description, list):
                fail(
                    f"Event '{event_id}' description must be a list."
                )
            validate_optional_string_list(
                description,
                (
                    f"Event '{event_id}' "
                    "description"
                ),
            )

        # ----------------------------------------------------
        # Featuring
        # ----------------------------------------------------

        featuring = event.get(
            "featuring",
            [],
        )

        if not isinstance(
            featuring,
            list,
        ):
            fail(
                f"Event '{event_id}' "
                "featuring must be a list."
            )

        validate_optional_string_list(
            featuring,
            (
                f"Event '{event_id}' "
                "featuring"
            ),
        )

        # ----------------------------------------------------
        # Media
        # ----------------------------------------------------

        media = event.get(
            "media"
        )

        if media is None:
            media = {}
        elif not isinstance(
            media,
            dict,
        ):
            fail(
                f"Event '{event_id}' media "
                "must be an object."
            )

        poster = media.get("poster")

        if poster is not None:
            if (
                not isinstance(poster, str)
                or not poster.strip()
            ):
                fail(
                    f"Event '{event_id}' media.poster "
                    "must be a non-empty string."
                )

            require_string(
                media,
                "poster_alt",
                (
                    f"Event '{event_id}' "
                    "media"
                ),
            )

            # Confirm configured poster exists in src/
            poster_path = (
                SRC_DIR
                / poster
            )

            if not poster_path.exists():
                fail(
                    f"Event '{event_id}' poster "
                    f"does not exist: {poster}"
                )

        card_image = media.get("card_image")

        if card_image is not None:
            if (
                not isinstance(card_image, str)
                or not card_image.strip()
            ):
                fail(
                    f"Event '{event_id}' media.card_image "
                    "must be a non-empty string."
                )

            card_image_path = SRC_DIR / card_image

            if not card_image_path.exists():
                fail(
                    f"Event '{event_id}' card image "
                    f"does not exist: {card_image}"
                )

        gallery = media.get(
            "gallery",
            [],
        )

        if not isinstance(
            gallery,
            list,
        ):
            fail(
                f"Event '{event_id}' "
                "media.gallery must be a list."
            )

        for index, gallery_item in enumerate(
            gallery,
            start=1,
        ):

            if not isinstance(
                gallery_item,
                dict,
            ):
                fail(
                    f"Event '{event_id}' "
                    f"gallery item {index} "
                    "must be an object."
                )

            gallery_image = require_string(
                gallery_item,
                "image",
                (
                    f"Event '{event_id}' "
                    f"gallery item {index}"
                ),
            )

            require_string(
                gallery_item,
                "alt",
                (
                    f"Event '{event_id}' "
                    f"gallery item {index}"
                ),
            )

            gallery_path = (
                SRC_DIR
                / gallery_image
            )

            if not gallery_path.exists():
                fail(
                    f"Event '{event_id}' "
                    f"gallery image does not exist: "
                    f"{gallery_image}"
                )

        # ----------------------------------------------------
        # External links
        # ----------------------------------------------------

        external_links = event.get(
            "external_links",
            {},
        )

        if not isinstance(
            external_links,
            dict,
        ):
            fail(
                f"Event '{event_id}' "
                "external_links must be an object."
            )

        for platform, link in (
            external_links.items()
        ):

            if not isinstance(
                link,
                dict,
            ):
                fail(
                    f"Event '{event_id}' "
                    f"external link '{platform}' "
                    "must be an object."
                )

            require_string(
                link,
                "label",
                (
                    f"Event '{event_id}' "
                    f"external link '{platform}'"
                ),
            )

            require_string(
                link,
                "url",
                (
                    f"Event '{event_id}' "
                    f"external link '{platform}'"
                ),
            )

        # ----------------------------------------------------
        # Shared site-link flags
        # ----------------------------------------------------

        for flag_name in (
            "use_site_youtube",
            "use_site_facebook",
            "use_site_directions",
        ):

            flag_value = event.get(
                flag_name
            )

            if flag_value not in (
                True,
                False,
            ):
                fail(
                    f"Event '{event_id}' "
                    f"{flag_name} must be "
                    "true or false."
                )

        # ----------------------------------------------------
        # Optional sort order
        # ----------------------------------------------------

        sort_order = event.get(
            "sort_order"
        )

        if (
            sort_order is not None
            and not isinstance(
                sort_order,
                int,
            )
        ):
            fail(
                f"Event '{event_id}' "
                "sort_order must be an integer."
            )

        try:
            validate_event_sessions(event)
        except SessionError as exc:
            fail(
                f"Event '{event_id}' has invalid sessions: {exc}"
            )


# ============================================================
# TESTIMONIALS.JSON VALIDATION
# ============================================================

def validate_testimonials(
    data: dict[str, Any],
) -> None:

    testimonials = require_list(
        data,
        "testimonials",
        "testimonials.json",
    )

    records = [
        item
        for item in testimonials
        if isinstance(item, dict)
    ]

    check_duplicate_ids(
        records,
        "testimonials.json",
    )

    for testimonial in published_only(
        records
    ):

        testimonial_id = require_string(
            testimonial,
            "id",
            "Published testimonial",
        )

        if (
            testimonial.get(
                "permission_confirmed"
            )
            is not True
        ):
            fail(
                f"Published testimonial "
                f"'{testimonial_id}' does not have "
                f"publication permission."
            )

        require_string(
            testimonial,
            "text",
            f"Testimonial '{testimonial_id}'",
        )


def _validated_thanksgiving_asset_path(
    photo_id: str,
    field: str,
    value: Any,
    expected_suffix: str,
) -> str:
    if not isinstance(value, str) or not value.strip():
        fail(
            f"Thanksgiving photo '{photo_id}' requires a "
            f"non-empty '{field}' path."
        )

    if "\\" in value or value.startswith("/"):
        fail(
            f"Thanksgiving photo '{photo_id}' has an unsafe "
            f"'{field}' path: {value}"
        )

    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        fail(
            f"Thanksgiving photo '{photo_id}' has an unsafe "
            f"'{field}' path: {value}"
        )

    expected = (
        f"{THANKSGIVING_ASSET_DIRECTORY}/"
        f"{photo_id}{expected_suffix}"
    )
    if value != expected:
        fail(
            f"Thanksgiving photo '{photo_id}' '{field}' path "
            f"must be '{expected}', got '{value}'."
        )

    relative = _normalise_asset_relative_path(value)
    if relative != expected:
        fail(
            f"Thanksgiving photo '{photo_id}' '{field}' path "
            f"resolved unexpectedly to '{relative}'."
        )

    return relative


def _inspect_thanksgiving_webp(
    relative_path: str,
    label: str,
) -> tuple[int, int]:
    data = (ASSETS_DIR / relative_path).read_bytes()

    if (
        len(data) < 12
        or data[:4] != b"RIFF"
        or data[8:12] != b"WEBP"
    ):
        fail(f"{label} is not a valid WebP file.")

    riff_size = int.from_bytes(data[4:8], "little")
    if riff_size + 8 != len(data):
        fail(f"{label} has an invalid RIFF size.")

    offset = 12
    image_width: int | None = None
    image_height: int | None = None
    canvas_width: int | None = None
    canvas_height: int | None = None
    has_image_chunk = False

    while offset < len(data):
        if offset + 8 > len(data):
            fail(f"{label} has a truncated WebP chunk header.")

        fourcc = data[offset:offset + 4]
        size = int.from_bytes(
            data[offset + 4:offset + 8],
            "little",
        )
        start = offset + 8
        end = start + size

        if end > len(data):
            fail(f"{label} has a truncated WebP chunk.")

        chunk = data[start:end]

        if fourcc in (b"EXIF", b"XMP "):
            fail(
                f"{label} contains embedded "
                f"{'EXIF' if fourcc == b'EXIF' else 'XMP'} metadata."
            )

        if fourcc in (b"ANIM", b"ANMF"):
            fail(f"{label} must be a static WebP image.")

        if fourcc == b"VP8X":
            if len(chunk) < 10:
                fail(f"{label} has an invalid VP8X header.")

            flags = chunk[0]
            if flags & 0x08 or flags & 0x04:
                fail(f"{label} declares embedded EXIF/XMP metadata.")
            if flags & 0x02:
                fail(f"{label} must not be animated.")

            canvas_width = 1 + int.from_bytes(chunk[4:7], "little")
            canvas_height = 1 + int.from_bytes(chunk[7:10], "little")

        elif fourcc == b"VP8 ":
            if (
                len(chunk) < 10
                or chunk[3:6] != b"\x9d\x01\x2a"
            ):
                fail(f"{label} has an invalid VP8 frame header.")

            image_width = int.from_bytes(chunk[6:8], "little") & 0x3FFF
            image_height = int.from_bytes(chunk[8:10], "little") & 0x3FFF
            if image_width <= 0 or image_height <= 0:
                fail(f"{label} has invalid VP8 dimensions.")
            has_image_chunk = True

        elif fourcc == b"VP8L":
            if len(chunk) < 5 or chunk[0] != 0x2F:
                fail(f"{label} has an invalid VP8L header.")

            bits = int.from_bytes(chunk[1:5], "little")
            image_width = (bits & 0x3FFF) + 1
            image_height = ((bits >> 14) & 0x3FFF) + 1
            has_image_chunk = True

        offset = end + (size & 1)
        if offset > len(data):
            fail(f"{label} has truncated WebP padding.")

    if offset != len(data):
        fail(f"{label} has trailing data after WebP chunks.")

    if (
        not has_image_chunk
        or image_width is None
        or image_height is None
    ):
        fail(f"{label} does not contain a WebP image bitstream.")

    if (
        canvas_width is not None
        and canvas_height is not None
        and (canvas_width, canvas_height) != (image_width, image_height)
    ):
        fail(f"{label} has mismatched WebP canvas dimensions.")

    return image_width, image_height


def validate_thanksgiving_gallery(
    gallery: dict[str, Any],
) -> None:
    if not isinstance(gallery, dict):
        fail("thanksgiving_gallery.json must contain an object.")

    photos = gallery.get("photos")
    if not isinstance(photos, list):
        fail("thanksgiving_gallery.json.photos must be a list.")

    expected_count = len(THANKSGIVING_PHOTO_FILENAMES)
    if len(photos) != expected_count:
        fail(
            "Thanksgiving gallery must contain exactly "
            f"{expected_count} photos; got {len(photos)}."
        )

    seen_ids: set[str] = set()
    seen_filenames: set[str] = set()
    referenced_paths: set[str] = set()

    for index, photo in enumerate(photos, start=1):
        label = f"Thanksgiving photo {index}"

        if not isinstance(photo, dict):
            fail(f"{label} must be an object.")

        photo_id = require_string(photo, "id", label)
        original_filename = require_string(
            photo,
            "original_filename",
            label,
        )

        if original_filename not in THANKSGIVING_PHOTO_FILENAMES:
            fail(
                f"{label} has an unapproved original_filename: "
                f"{original_filename}"
            )

        if original_filename in seen_filenames:
            fail(
                f"Duplicate Thanksgiving photo: "
                f"{original_filename}"
            )

        expected_filename = THANKSGIVING_PHOTO_FILENAMES[index - 1]
        if original_filename != expected_filename:
            fail(
                f"{label} must be '{expected_filename}' to preserve "
                f"the approved gallery order; got '{original_filename}'."
            )

        expected_id = Path(original_filename).stem
        if photo_id != expected_id:
            fail(
                f"{label} id must be '{expected_id}', got '{photo_id}'."
            )

        if photo_id in seen_ids:
            fail(f"Duplicate Thanksgiving photo id: {photo_id}")

        order = photo.get("order")
        if (
            isinstance(order, bool)
            or not isinstance(order, int)
            or order != index
        ):
            fail(
                f"Thanksgiving photo '{photo_id}' order must be "
                f"{index}; got {order!r}."
            )

        require_string(photo, "alt", f"Thanksgiving photo '{photo_id}'")

        if "caption" in photo and photo["caption"] is not None:
            require_string(
                photo,
                "caption",
                f"Thanksgiving photo '{photo_id}'",
            )

        placements = photo.get("placements")
        if (
            not isinstance(placements, list)
            or not placements
            or any(
                not isinstance(item, str)
                or not item.strip()
                for item in placements
            )
        ):
            fail(
                f"Thanksgiving photo '{photo_id}' must have a "
                "non-empty placements list of strings."
            )
        if len(set(placements)) != len(placements):
            fail(
                f"Thanksgiving photo '{photo_id}' has duplicate "
                "placements."
            )
        placement_set = set(placements)
        if not placement_set <= THANKSGIVING_ALLOWED_PLACEMENTS:
            fail(
                f"Thanksgiving photo '{photo_id}' has an invalid "
                "placement."
            )
        required_placements = THANKSGIVING_REQUIRED_PLACEMENTS[
            original_filename
        ]
        if not required_placements <= placement_set:
            fail(
                f"Thanksgiving photo '{photo_id}' is missing required "
                "placements."
            )

        width = photo.get("width")
        height = photo.get("height")
        thumb_width = photo.get("thumb_width")
        thumb_height = photo.get("thumb_height")
        for field, value in (
            ("width", width),
            ("height", height),
            ("thumb_width", thumb_width),
            ("thumb_height", thumb_height),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or value <= 0
            ):
                fail(
                    f"Thanksgiving photo '{photo_id}' '{field}' must be "
                    "a positive integer."
                )

        thumb_relative = _validated_thanksgiving_asset_path(
            photo_id,
            "thumb",
            photo.get("thumb"),
            "-thumb.webp",
        )
        large_relative = _validated_thanksgiving_asset_path(
            photo_id,
            "large",
            photo.get("large"),
            ".webp",
        )

        for field, relative in (
            ("thumb", thumb_relative),
            ("large", large_relative),
        ):
            if relative in referenced_paths:
                fail(
                    f"Thanksgiving gallery references duplicate asset: "
                    f"{relative}"
                )
            referenced_paths.add(relative)

        actual_thumb_size = _inspect_thanksgiving_webp(
            thumb_relative,
            f"Thanksgiving photo '{photo_id}' thumbnail",
        )
        if actual_thumb_size != (thumb_width, thumb_height):
            fail(
                f"Thanksgiving photo '{photo_id}' thumbnail dimensions "
                f"{actual_thumb_size[0]}x{actual_thumb_size[1]} do not "
                f"match manifest {thumb_width}x{thumb_height}."
            )

        actual_large_size = _inspect_thanksgiving_webp(
            large_relative,
            f"Thanksgiving photo '{photo_id}' large image",
        )
        if actual_large_size != (width, height):
            fail(
                f"Thanksgiving photo '{photo_id}' large dimensions "
                f"{actual_large_size[0]}x{actual_large_size[1]} do not "
                f"match manifest {width}x{height}."
            )

        seen_ids.add(photo_id)
        seen_filenames.add(original_filename)

    if seen_filenames != set(THANKSGIVING_PHOTO_FILENAMES):
        fail("Thanksgiving gallery does not contain the approved photos.")

    asset_directory = ASSETS_DIR / THANKSGIVING_ASSET_DIRECTORY
    if not asset_directory.is_dir():
        fail(
            "Thanksgiving asset directory is missing: "
            f"{THANKSGIVING_ASSET_DIRECTORY}"
        )

    existing_paths: set[str] = set()
    for entry in asset_directory.iterdir():
        if not entry.is_file():
            fail(
                "Thanksgiving asset directory contains a non-file "
                f"entry: {entry.name}"
            )
        existing_paths.add(entry.relative_to(ASSETS_DIR).as_posix())

    if existing_paths != referenced_paths:
        missing = sorted(referenced_paths - existing_paths)
        extra = sorted(existing_paths - referenced_paths)
        fail(
            "Thanksgiving asset directory does not match the manifest; "
            f"missing={missing}, extra={extra}"
        )


# ============================================================
# VALIDATE ALL SOURCE DATA
# ============================================================

def validate_all_data(
    data: dict[str, dict[str, Any]],
) -> None:

    validate_site_data(
        data["site"]
    )

    validate_home_data(
        data["home"]
    )

    validate_about_data(
        data["about"]
    )

    validate_give_data(
        data["give"]
    )

    validate_ministries(
        data["ministries"]
    )

    validate_programmes(
        data["programmes"]
    )

    validate_sermons(
        data["sermons"]
    )

    validate_events(
        data["events"]
    )

    event_ids = {
        item.get("id")
        for item in data["events"].get("events", [])
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and item["id"].strip()
    }

    try:
        validate_event_videos(
            data["event_videos"],
            event_ids,
        )
    except EventVideoError as exc:
        fail(str(exc))

    validate_testimonials(
        data["testimonials"]
    )

    if "thanksgiving_gallery" not in data:
        fail(
            "Source data is missing 'thanksgiving_gallery'."
        )

    validate_thanksgiving_gallery(
        data["thanksgiving_gallery"]
    )


# ============================================================
# COMING UP NEXT PUBLIC PAYLOAD
# ============================================================

COUNTDOWN_PROGRAMME_IDS = (
    "wednesday-overnight-prayers",
    "last-friday-overnight-prayers",
)
COUNTDOWN_TIMEZONE = "Africa/Kampala"
COUNTDOWN_ZONE = ZoneInfo(COUNTDOWN_TIMEZONE)
COUNTDOWN_PROGRAMMES_URL = "/programmes/"


def _countdown_safe_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if candidate.startswith(("https://", "http://")):
        return candidate
    return None


def _countdown_valid_hhmm(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    parts = value.split(":")
    if len(parts) != 2:
        return None
    try:
        hour, minute = (int(part) for part in parts)
    except ValueError:
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return f"{hour:02d}:{minute:02d}"


def _countdown_end_day_offset(start_time: str, end_time: str) -> int:
    return 1 if end_time <= start_time else 0


def _countdown_exceptions(programme: dict[str, Any]) -> list[dict[str, Any]]:
    normalized = []
    exceptions = programme.get("exceptions") or []
    if not isinstance(exceptions, list):
        return normalized
    for exception in exceptions:
        if isinstance(exception, str):
            normalized.append(
                {"date": exception[:10], "cancelled": True}
            )
            continue
        if not isinstance(exception, dict):
            continue
        date_key = (
            exception.get("date")
            or exception.get("occurrence_date")
            or exception.get("start_date")
        )
        if not date_key and exception.get("start_at"):
            try:
                parsed = datetime.fromisoformat(
                    str(exception["start_at"]).replace("Z", "+00:00")
                )
                date_key = parsed.astimezone(COUNTDOWN_ZONE).date().isoformat()
            except ValueError:
                date_key = None
        if not date_key:
            continue
        entry: dict[str, Any] = {
            "date": str(date_key)[:10],
            "cancelled": bool(
                exception.get("cancelled")
                or exception.get("status") == "cancelled"
                or exception.get("type") == "cancelled"
            ),
        }
        for source, target in (
            ("start_time", "startTime"),
            ("end_time", "endTime"),
            ("start_at", "startAt"),
            ("end_at", "endAt"),
        ):
            value = exception.get(source)
            if value:
                entry[target] = str(value)
        normalized.append(entry)
    return normalized


def _countdown_service_entry(
    service: dict[str, Any],
    directions_url: str | None,
) -> dict[str, Any] | None:
    service_id = service.get("id")
    day = service.get("day")
    start_time = _countdown_valid_hhmm(service.get("start_time"))
    end_time = _countdown_valid_hhmm(service.get("end_time"))
    if (
        not isinstance(service_id, str)
        or not isinstance(day, str)
        or not day
        or not start_time
        or not end_time
    ):
        return None
    name = str(service.get("name") or "Service").strip()
    if not name.lower().startswith(day.lower() + " "):
        name = f"{day} {name}"
    return {
        "kind": "service",
        "id": service_id,
        "name": name,
        "venue": service.get("venue") or None,
        "directionsUrl": directions_url,
        "recurrence": {
            "type": "weekly",
            "weekday": day,
            "startTime": start_time,
            "endTime": end_time,
            "endDayOffset": _countdown_end_day_offset(start_time, end_time),
            "timezone": COUNTDOWN_TIMEZONE,
        },
        "exceptions": [],
    }


def _countdown_programme_entry(
    programme: dict[str, Any],
    directions_url: str | None,
) -> dict[str, Any] | None:
    programme_id = programme.get("id")
    recurrence = programme.get("recurrence")
    if not isinstance(programme_id, str) or not isinstance(recurrence, dict):
        return None
    recurrence_type = recurrence.get("type")
    weekday = recurrence.get("weekday") or programme.get("day")
    start_time = _countdown_valid_hhmm(
        recurrence.get("start_time") or programme.get("start_time")
    )
    end_time = _countdown_valid_hhmm(
        recurrence.get("end_time") or programme.get("end_time")
    )
    if (
        recurrence_type not in ("weekly", "monthly_last_weekday")
        or not isinstance(weekday, str)
        or not weekday
        or not start_time
        or not end_time
    ):
        return None
    timezone = (
        recurrence.get("timezone")
        or programme.get("timezone")
        or COUNTDOWN_TIMEZONE
    )
    return {
        "kind": "programme",
        "id": programme_id,
        "name": programme.get("name") or programme_id,
        "venue": programme.get("venue") or None,
        "directionsUrl": directions_url,
        "recurrence": {
            "type": recurrence_type,
            "weekday": weekday,
            "startTime": start_time,
            "endTime": end_time,
            "endDayOffset": _countdown_end_day_offset(start_time, end_time),
            "timezone": timezone,
        },
        "exceptions": _countdown_exceptions(programme),
    }


def _countdown_event_entry(
    event: dict[str, Any],
    directions_url: str | None,
) -> dict[str, Any] | None:
    event_id = event.get("id")
    if not isinstance(event_id, str) or not event_id:
        return None
    title = event.get("title") or event.get("activity") or "Church Event"
    start_date = event.get("date")
    end_date = event.get("end_date") or start_date
    start_time = _countdown_valid_hhmm(event.get("start_time"))
    end_time = _countdown_valid_hhmm(event.get("end_time"))
    sessions_payload = []
    raw_sessions = event.get("sessions")
    if isinstance(raw_sessions, list) and raw_sessions:
        normalized_sessions = []
        for raw_session in raw_sessions:
            if not isinstance(raw_session, dict):
                return None
            try:
                start_at = datetime.fromisoformat(
                    str(raw_session["start_at"]).replace("Z", "+00:00")
                )
                end_at = datetime.fromisoformat(
                    str(raw_session["end_at"]).replace("Z", "+00:00")
                )
            except (KeyError, ValueError):
                return None
            if start_at.tzinfo is None or end_at.tzinfo is None:
                return None
            normalized_sessions.append(
                {
                    "session_id": str(raw_session.get("session_id") or ""),
                    "programme_day_id": str(
                        raw_session.get("programme_day_id") or ""
                    ),
                    "start_at": start_at,
                    "end_at": end_at,
                }
            )
        normalized_sessions.sort(
            key=lambda item: (
                item["start_at"],
                item["end_at"],
                item["session_id"],
            )
        )
        day_ids: list[str] = []
        for session in normalized_sessions:
            day_id = session["programme_day_id"]
            if day_id not in day_ids:
                day_ids.append(day_id)
        day_numbers = {
            day_id: index + 1 for index, day_id in enumerate(day_ids)
        }
        for session in normalized_sessions:
            sessions_payload.append(
                {
                    "sessionId": session["session_id"],
                    "programmeDayId": session["programme_day_id"],
                    "startAt": session["start_at"].isoformat(),
                    "endAt": session["end_at"].isoformat(),
                    "label": format_session_label(
                        {
                            "start_at": session["start_at"],
                            "end_at": session["end_at"],
                        }
                    ),
                    "dayLabel": (
                        f"Day {day_numbers[session['programme_day_id']]} "
                        f"of {len(day_ids)}"
                    ),
                }
            )
    if not isinstance(start_date, str) or not start_date:
        return None
    return {
        "kind": "event",
        "id": event_id,
        "name": title,
        "venue": event.get("venue_short") or event.get("venue") or None,
        "directionsUrl": directions_url,
        "url": f"/events/#{event_id}",
        "startDate": start_date,
        "endDate": end_date if isinstance(end_date, str) else start_date,
        "startTime": start_time,
        "endTime": end_time,
        "hasConfirmedTime": bool(start_time),
        "sessions": sessions_payload,
    }


def build_countdown_payload(
    site_data: dict[str, Any],
    service_times: list[dict[str, Any]],
    programmes: list[dict[str, Any]],
    upcoming_events: list[dict[str, Any]],
    ongoing_events: list[dict[str, Any]],
) -> dict[str, Any]:
    location = site_data.get("location") or {}
    directions_url = _countdown_safe_url(
        location.get("directions_url")
        or location.get("google_maps_url")
    )
    gatherings: list[dict[str, Any]] = []

    for service in service_times:
        if service.get("day") != "Sunday":
            continue
        entry = _countdown_service_entry(service, directions_url)
        if entry:
            gatherings.append(entry)

    allowed_programme_ids = set(COUNTDOWN_PROGRAMME_IDS)
    for programme in programmes:
        if programme.get("id") not in allowed_programme_ids:
            continue
        entry = _countdown_programme_entry(programme, directions_url)
        if entry:
            gatherings.append(entry)

    seen_event_ids: set[str] = set()
    for event in [*upcoming_events, *ongoing_events]:
        event_id = event.get("id")
        if (
            not isinstance(event_id, str)
            or event_id in seen_event_ids
            or event.get("published") is not True
            or event.get("countdown_enabled") is not True
        ):
            continue
        event_directions = (
            directions_url
            if event.get("use_site_directions") is True
            else None
        )
        entry = _countdown_event_entry(event, event_directions)
        if entry:
            seen_event_ids.add(event_id)
            gatherings.append(entry)

    return {
        "timezone": COUNTDOWN_TIMEZONE,
        "programmesUrl": COUNTDOWN_PROGRAMMES_URL,
        "directionsUrl": directions_url,
        "gatherings": gatherings,
    }


# ============================================================
# PREPARE TEMPLATE DATA
# ============================================================

def prepare_context(
    data: dict[str, dict[str, Any]],
) -> dict[str, Any]:

    site_data = data["site"]
    home_data = data["home"]
    about_data = data["about"]
    give_data = data["give"]

    # --------------------------------------------------------
    # Home configuration
    # --------------------------------------------------------

    home = home_data.get(
        "home",
        {},
    )

    # --------------------------------------------------------
    # About institutional content
    # --------------------------------------------------------

    about = about_data.get(
        "about",
        {},
    )

    # --------------------------------------------------------
    # Giving content
    # --------------------------------------------------------

    giving = give_data.get(
        "giving",
        {},
    )

    event_policy = load_event_policy()
    build_now = _resolve_build_now()

    # --------------------------------------------------------
    # Leadership
    # --------------------------------------------------------

    leadership = published_only(
        [
            item
            for item in about_data.get(
                "leadership",
                [],
            )
            if isinstance(item, dict)
        ]
    )

    leadership.sort(
        key=lambda item: item.get(
            "sort_order",
            9999,
        )
    )

    # --------------------------------------------------------
    # Teams
    # --------------------------------------------------------

    teams = published_only(
        [
            item
            for item in about_data.get(
                "teams",
                [],
            )
            if isinstance(item, dict)
        ]
    )

    teams.sort(
        key=lambda item: item.get(
            "sort_order",
            9999,
        )
    )

    # --------------------------------------------------------
    # Branches
    # --------------------------------------------------------

    branches = [
        item
        for item in about_data.get(
            "branches",
            [],
        )
        if isinstance(item, dict)
    ]

    branches.sort(
        key=lambda item: item.get(
            "sort_order",
            9999,
        )
    )

    # --------------------------------------------------------
    # Service times
    # --------------------------------------------------------

    service_times = published_only(
        [
            dict(item)
            for item in site_data.get(
                "service_times",
                [],
            )
            if isinstance(item, dict)
        ]
    )

    service_times.sort(
        key=lambda item: item.get(
            "sort_order",
            9999,
        )
    )

    for service in service_times:
        start_label = format_time_12h(service.get("start_time", ""))
        end_label = format_time_12h(service.get("end_time", ""))
        if start_label and end_label:
            service["display_time_range"] = f"{start_label} \u2013 {end_label}"

    # --------------------------------------------------------
    # Social links
    # --------------------------------------------------------

    social_links = published_only(
        [
            item
            for item in site_data.get(
                "social_links",
                [],
            )
            if isinstance(item, dict)
        ]
    )

    social_links.sort(
        key=lambda item: item.get(
            "sort_order",
            9999,
        )
    )

    # --------------------------------------------------------
    # Ministries
    # --------------------------------------------------------

    ministries = published_only(
        [
            item
            for item in data["ministries"].get(
                "ministries",
                [],
            )
            if isinstance(item, dict)
        ]
    )

    ministries.sort(
        key=lambda item: item.get(
            "sort_order",
            9999,
        )
    )

    # --------------------------------------------------------
    # Programmes
    # --------------------------------------------------------

    programmes = published_only(
        [
            dict(item)
            for item in data["programmes"].get(
                "programmes",
                [],
            )
            if isinstance(item, dict)
        ]
    )

    programmes.sort(
        key=lambda item: item.get(
            "sort_order",
            9999,
        )
    )

    for programme in programmes:
        if programme.get("recurrence"):
            programme_id = programme.get("id", "unknown")
            try:
                programme["recurrence_description"] = describe_recurrence(programme)
                programme["next_occurrences"] = [
                    occurrence_to_template_dict(occurrence)
                    for occurrence in next_occurrences(
                        programme,
                        build_now,
                        count=3,
                    )
                ]
                visibility = get_programme_visibility(
                    programme,
                    build_now,
                )
                if visibility is not None:
                    programme["visibility"] = visibility
            except RecurrenceError as exc:
                fail(
                    f"Programme '{programme_id}' recurrence could not be rendered: {exc}"
                )

    programme_day_order = [
        day for day in WEEKDAYS
        if any(programme.get("day") == day for programme in programmes)
    ]
    for programme in programmes:
        day = programme.get("day")
        if day and day not in programme_day_order:
            programme_day_order.append(day)
    programme_overlaps = detect_schedule_overlaps(programmes)

    # --------------------------------------------------------
    # Sermons
    # --------------------------------------------------------

    sermons = published_only(
        [
            dict(item)
            for item in data["sermons"].get(
                "sermons",
                [],
            )
            if isinstance(item, dict)
        ]
    )

    # --------------------------------------------------------
    # Sermon presentation data
    # --------------------------------------------------------
    #
    # sermons.json remains the canonical source:
    #
    #     "date": "2026-10-04"
    #
    # The build adds a presentation-only value:
    #
    #     "display_date": "4 October 2026"
    #
    # Because each sermon is copied above with dict(item),
    # the source JSON data is not modified.
    # --------------------------------------------------------

    for sermon in sermons:

        sermon_id = sermon.get(
            "id",
            "unknown",
        )

        sermon["display_date"] = (
            format_sermon_display_date(
                sermon["date"],
                f"Sermon '{sermon_id}' date",
            )
        )

    # Newest sermon first.
    sermons.sort(
        key=lambda item: (
            item.get("date")
            or ""
        ),
        reverse=True,
    )

    # --------------------------------------------------------
    # Events
    # --------------------------------------------------------

    event_records = [
        item
        for item in data["events"].get(
            "events",
            [],
        )
        if isinstance(item, dict)
    ]
    report_event_lifecycle_diagnostics(
        event_records,
        event_policy,
        build_now,
    )

    display_events = []
    for event in event_records:
        event_id = event.get("id", "unknown")
        try:
            status = evaluate_event_lifecycle(
                event,
                event_policy,
                build_now,
            )
            if not status["is_public_eligible"] or status["temporal"] not in (
                "Upcoming",
                "Ongoing",
                "Previous",
            ):
                continue
            display_events.append(
                enrich_event_for_display(
                    event,
                    event_policy,
                    build_now,
                    status=status,
                )
            )
        except SessionError as exc:
            fail(
                f"Event '{event_id}' has invalid sessions: {exc}"
            )

    display_events.sort(
        key=lambda item: (
            item.get("date")
            or ""
        )
    )
    events = display_events

    # --------------------------------------------------------
    # Event lifecycle collections
    # --------------------------------------------------------

    event_collections = compute_event_collections(
        event_records,
        event_policy,
        build_now,
    )

    videos_by_event = published_videos_by_event(
        data["event_videos"]
    )

    for event in (
        events
        + event_collections["upcoming"]
        + event_collections["ongoing"]
        + event_collections["previous"]
        + event_collections["archived"]
    ):
        event["videos"] = videos_by_event.get(
            event.get("id"),
            [],
        )

    # --------------------------------------------------------
    # Testimonials
    # --------------------------------------------------------

    testimonials = published_only(
        [
            item
            for item in data[
                "testimonials"
            ].get(
                "testimonials",
                [],
            )
            if isinstance(item, dict)
        ]
    )

    # --------------------------------------------------------
    # Navigation
    # --------------------------------------------------------

    navigation = [
        {
            "name": page["name"],
            "slug": (
                page["slug"]
                or "home"
            ),
            "url": (
                "/"
                if page["slug"] == ""
                else f"/{page['slug']}/"
            ),
        }
        for page in PAGES
    ]

    # --------------------------------------------------------
    # Shared template context
    # --------------------------------------------------------

    coming_up_next = build_countdown_payload(
        site_data,
        service_times,
        programmes,
        event_collections["upcoming"],
        event_collections["ongoing"],
    )

    gallery_data = data.get(
        "thanksgiving_gallery",
        {},
    )
    thanksgiving_gallery = sorted(
        [
            item
            for item in gallery_data.get(
                "photos",
                [],
            )
            if isinstance(item, dict)
        ],
        key=lambda item: item.get(
            "order",
            0,
        ),
    )
    thanksgiving_by_id = {
        photo["id"]: photo
        for photo in thanksgiving_gallery
        if isinstance(photo.get("id"), str)
    }

    def thanksgiving_photo(
        photo_id: str,
    ) -> dict[str, Any]:
        photo = thanksgiving_by_id.get(photo_id)
        if photo is None:
            fail(f"Unknown Thanksgiving photo id: {photo_id}")
        return photo

    thanksgiving_lightbox = [
        {
            "id": photo["id"],
            "src": asset_url(photo["large"]),
            "alt": photo["alt"],
            "caption": photo.get("caption") or "",
            "width": photo["width"],
            "height": photo["height"],
        }
        for photo in thanksgiving_gallery
    ]

    base_url = resolve_base_url(
        site_data.get(
            "site",
            {},
        )
    )

    return {
        # Global site information
        "site": site_data.get(
            "site",
            {},
        ),

        # Default social sharing image
        "default_og_image_url": absolute_asset_url(
            base_url,
            DEFAULT_SHARE_IMAGE,
        ),
        "default_og_image_alt": DEFAULT_SHARE_IMAGE_ALT,

        # Home-page configuration
        "home": home,

        # About-page institutional information
        "about": about,

        # About-page collections
        "leadership": leadership,
        "teams": teams,
        "branches": branches,

        # Global site collections/configuration
        "contact": site_data.get(
            "contact",
            {},
        ),
        "service_times": service_times,
        "location": site_data.get(
            "location",
            {},
        ),
        "social_links": social_links,
        "livestream": site_data.get(
            "livestream",
            {},
        ),

        # Give-page content
        "giving": giving,

        # Content collections
        "ministries": ministries,
        "programmes": programmes,
        "programme_day_order": programme_day_order,
        "programme_overlaps": programme_overlaps,
        "sermons": sermons,
        "events": events,
        "upcoming_events": event_collections["upcoming"],
        "ongoing_events": event_collections["ongoing"],
        "coming_up_next": coming_up_next,
        "previous_events": event_collections["previous"],
        "archived_events": event_collections["archived"],
        "event_policy": event_policy,
        "build_now": build_now.isoformat(),
        "testimonials": testimonials,
        "thanksgiving_gallery": thanksgiving_gallery,
        "thanksgiving_by_id": thanksgiving_by_id,
        "thanksgiving_photo": thanksgiving_photo,
        "thanksgiving_lightbox": thanksgiving_lightbox,

        # Navigation
        "navigation": navigation,

        # Deployment metadata
        "base_url": base_url,
    }


# ============================================================
# JINJA
# ============================================================

def create_environment() -> Environment:

    environment = Environment(
        loader=FileSystemLoader(
            [
                str(TEMPLATES_DIR),
                str(COMPONENTS_DIR),
            ]
        ),
        autoescape=select_autoescape(
            enabled_extensions=(
                "html",
                "xml",
            ),
            default_for_string=True,
        ),
        trim_blocks=True,
        lstrip_blocks=True,
    )

    environment.globals["asset_url"] = asset_url

    return environment


# ============================================================
# OUTPUT HELPERS
# ============================================================

def clean_dist() -> None:

    if DIST_DIR.exists():
        for child in DIST_DIR.iterdir():
            if child.name == ".gitkeep":
                continue

            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()

    DIST_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )


def output_path_for_slug(
    slug: str,
) -> Path:

    if slug == "":
        return (
            DIST_DIR
            / "index.html"
        )

    directory = (
        DIST_DIR
        / slug
    )

    directory.mkdir(
        parents=True,
        exist_ok=True,
    )

    return (
        directory
        / "index.html"
    )


def render_pages(
    environment: Environment,
    shared_context: dict[str, Any],
) -> None:

    for page in PAGES:

        template = (
            environment.get_template(
                page["template"]
            )
        )

        canonical_url = (
            f"{shared_context['base_url']}/"
            if page["slug"] == ""
            else (
                f"{shared_context['base_url']}/"
                f"{page['slug']}/"
            )
        )

        page_description = (
            page.get("description")
            or shared_context["site"].get("description")
            or ""
        )
        og_image = page.get("og_image") or DEFAULT_SHARE_IMAGE
        og_image_alt = (
            page.get("og_image_alt")
            or DEFAULT_SHARE_IMAGE_ALT
        )

        context = {
            **shared_context,
            "current_page": (
                page["slug"]
                or "home"
            ),
            "page_name": page["name"],
            "canonical_url": canonical_url,
            "meta_description": page_description,
            "og_image_url": absolute_asset_url(
                shared_context["base_url"],
                og_image,
            ),
            "og_image_alt": og_image_alt,
        }

        html = template.render(
            **context
        )

        output_path = (
            output_path_for_slug(
                page["slug"]
            )
        )

        output_path.write_text(
            html,
            encoding="utf-8",
        )

        print(
            "GENERATED: "
            f"{output_path.relative_to(PROJECT_ROOT)}"
        )


def copy_assets() -> None:

    if not ASSETS_DIR.exists():
        fail(
            f"Assets directory not found: "
            f"{ASSETS_DIR}"
        )

    destination = (
        DIST_DIR
        / "assets"
    )

    shutil.copytree(
        ASSETS_DIR,
        destination,
        dirs_exist_ok=True,
    )

    print(
        "COPIED: "
        f"{destination.relative_to(PROJECT_ROOT)}"
    )

    favicon_source = ASSETS_DIR / Path(
        ROOT_FAVICON_ASSET
    ).relative_to("assets")

    if not favicon_source.is_file():
        fail(
            f"Favicon not found: {favicon_source}"
        )

    shutil.copy2(
        favicon_source,
        DIST_DIR / "favicon.ico",
    )

    print("COPIED: dist/favicon.ico")


# ============================================================
# SUPPORTING FILES
# ============================================================

def resolve_base_url(
    site: dict[str, Any],
) -> str:

    environment_url = os.getenv(
        "SITE_BASE_URL"
    )

    configured_url = site.get(
        "base_url"
    )

    base_url = (
        environment_url
        or configured_url
        or "http://localhost:8000"
    )

    base_url = base_url.rstrip(
        "/"
    )

    if "localhost" in base_url:
        warn(
            "Using development SITE_BASE_URL "
            f"'{base_url}'. "
            "Set SITE_BASE_URL before "
            "production build."
        )

    return base_url


def generate_sitemap(
    base_url: str,
) -> None:

    urls: list[str] = []

    for page in PAGES:

        if page["slug"]:
            url = (
                f"{base_url}/"
                f"{page['slug']}/"
            )
        else:
            url = (
                f"{base_url}/"
            )

        urls.append(url)

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            '<urlset '
            'xmlns="http://www.sitemaps.org/'
            'schemas/sitemap/0.9">'
        ),
    ]

    for url in urls:
        lines.extend(
            [
                "  <url>",
                f"    <loc>{url}</loc>",
                "  </url>",
            ]
        )

    lines.append(
        "</urlset>"
    )

    path = (
        DIST_DIR
        / "sitemap.xml"
    )

    path.write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )

    print(
        "GENERATED: dist/sitemap.xml"
    )


def generate_robots(
    base_url: str,
) -> None:

    content = (
        "User-agent: *\n"
        "Allow: /\n"
        f"Sitemap: {base_url}/sitemap.xml\n"
    )

    path = (
        DIST_DIR
        / "robots.txt"
    )

    path.write_text(
        content,
        encoding="utf-8",
    )

    print(
        "GENERATED: dist/robots.txt"
    )


def generate_headers() -> None:

    # Cloudflare Pages reads _headers; GitHub Pages ignores it.
    # Asset filenames are stable, so _headers keeps a conservative
    # one-day cache while the ?v=<hash> query string busts changes.
    content = (
        "/*\n"
        "  X-Content-Type-Options: nosniff\n"
        "  Referrer-Policy: strict-origin-when-cross-origin\n"
        "  X-Frame-Options: DENY\n"
        "\n"
        "/*.html\n"
        "  Cache-Control: public, max-age=0, must-revalidate\n"
        "\n"
        "/\n"
        "  Cache-Control: public, max-age=0, must-revalidate\n"
        "\n"
        "/assets/*\n"
        "  Cache-Control: public, max-age=86400, stale-while-revalidate=604800\n"
    )

    path = (
        DIST_DIR
        / "_headers"
    )

    path.write_text(
        content,
        encoding="utf-8",
    )

    print(
        "GENERATED: dist/_headers"
    )


def generate_404(
    environment: Environment,
    shared_context: dict[str, Any],
) -> None:

    template = (
        environment.get_template(
            "404.html"
        )
    )

    context = {
        **shared_context,
        "current_page": "404",
        "page_name": "Page Not Found",
        "meta_description": (
            shared_context["site"].get("description")
            or ""
        ),
    }

    html = template.render(
        **context
    )

    path = (
        DIST_DIR
        / "404.html"
    )

    path.write_text(
        html,
        encoding="utf-8",
    )

    print(
        "GENERATED: dist/404.html"
    )


# ============================================================
# OUTPUT VALIDATION
# ============================================================

def validate_output() -> None:

    expected_files = [
        DIST_DIR / "index.html",
        DIST_DIR / "about" / "index.html",
        DIST_DIR / "ministries" / "index.html",
        DIST_DIR / "sermons" / "index.html",
        DIST_DIR / "programmes" / "index.html",
        DIST_DIR / "events" / "index.html",
        DIST_DIR / "give" / "index.html",
        DIST_DIR / "contact" / "index.html",
        DIST_DIR / "404.html",
        DIST_DIR / "favicon.ico",
        DIST_DIR / "robots.txt",
        DIST_DIR / "sitemap.xml",
        DIST_DIR / "_headers",
        DIST_DIR / "assets" / "css" / "main.css",
        DIST_DIR / "assets" / "css" / "responsive.css",
        DIST_DIR / "assets" / "js" / "main.js",
        DIST_DIR / "assets" / "images" / "branding" / "favicon.ico",
        DIST_DIR / "assets" / "images" / "branding" / "favicon-32x32.png",
        DIST_DIR / "assets" / "images" / "branding" / "icon-192x192.png",
        DIST_DIR / "assets" / "images" / "branding" / "apple-touch-icon.png",
        DIST_DIR / "assets" / "images" / "branding" / "og-share.jpg",
    ]

    missing = [
        path
        for path in expected_files
        if not path.exists()
    ]

    if missing:

        missing_text = "\n".join(
            (
                "  - "
                f"{path.relative_to(PROJECT_ROOT)}"
            )
            for path in missing
        )

        fail(
            "Build completed but expected output "
            f"is missing:\n{missing_text}"
        )

    for output_path in DIST_DIR.rglob("*"):
        if not output_path.is_file():
            continue
        if (
            output_path.suffix.lower() == ".zip"
            or "divine_pics_full" in output_path.parts
            or "divine_pics_summary" in output_path.parts
        ):
            fail(
                "Build output contains a raw source artifact: "
                f"{output_path.relative_to(PROJECT_ROOT)}"
            )

    thanksgiving_output_dir = (
        DIST_DIR
        / "assets"
        / THANKSGIVING_ASSET_DIRECTORY
    )
    if not thanksgiving_output_dir.is_dir():
        fail(
            "Build output is missing the Thanksgiving asset directory."
        )

    expected_thanksgiving_names = {
        name
        for filename in THANKSGIVING_PHOTO_FILENAMES
        for name in (
            f"{Path(filename).stem}.webp",
            f"{Path(filename).stem}-thumb.webp",
        )
    }
    actual_thanksgiving_names: set[str] = set()
    for output_path in thanksgiving_output_dir.iterdir():
        if not output_path.is_file():
            fail(
                "Thanksgiving output directory contains a "
                f"non-file entry: {output_path.name}"
            )
        actual_thanksgiving_names.add(output_path.name)

    if actual_thanksgiving_names != expected_thanksgiving_names:
        missing_gallery = sorted(
            expected_thanksgiving_names - actual_thanksgiving_names
        )
        extra_gallery = sorted(
            actual_thanksgiving_names - expected_thanksgiving_names
        )
        fail(
            "Thanksgiving output assets do not match the approved "
            f"manifest; missing={missing_gallery}, extra={extra_gallery}"
        )


# ============================================================
# WARNING REPORT
# ============================================================

def print_warnings() -> None:

    if not warnings:
        print(
            "\nNo build warnings."
        )
        return

    print(
        f"\nBUILD WARNINGS "
        f"({len(warnings)}):"
    )

    for warning in warnings:
        print(
            f"  WARNING: {warning}"
        )


# ============================================================
# MAIN BUILD
# ============================================================

def build() -> None:

    # Prevent duplicate warnings if build() is called
    # more than once in the same Python process.
    warnings.clear()

    print(
        "=" * 60
    )

    print(
        "Divine River Church - "
        "Version 1 Static Build"
    )

    print(
        "=" * 60
    )

    print(
        "\n1. Loading JSON data..."
    )

    data = load_all_data()

    print(
        "2. Validating source data..."
    )

    validate_all_data(
        data
    )

    print(
        "3. Preparing published content..."
    )

    context = prepare_context(
        data
    )

    base_url = context["base_url"]

    print(
        "4. Cleaning dist/..."
    )

    clean_dist()

    print(
        "5. Initialising Jinja..."
    )

    environment = (
        create_environment()
    )

    print(
        "6. Rendering pages..."
    )

    render_pages(
        environment,
        context,
    )

    print(
        "7. Copying assets..."
    )

    copy_assets()

    print(
        "8. Generating supporting files..."
    )

    generate_404(
        environment,
        context,
    )

    generate_sitemap(
        base_url
    )

    generate_robots(
        base_url
    )

    generate_headers()

    print(
        "9. Validating generated output..."
    )

    validate_output()

    print_warnings()

    print(
        "\n" + "=" * 60
    )

    print(
        "BUILD PASSED"
    )

    print(
        "=" * 60
    )

    print(
        f"\nOutput directory: "
        f"{DIST_DIR}"
    )


if __name__ == "__main__":

    try:

        build()

    except BuildValidationError as exc:

        print(
            "\nBUILD FAILED",
            file=sys.stderr,
        )

        print(
            f"ERROR: {exc}",
            file=sys.stderr,
        )

        sys.exit(1)

    except Exception as exc:

        print(
            "\nBUILD FAILED",
            file=sys.stderr,
        )

        print(
            (
                "UNEXPECTED ERROR: "
                f"{type(exc).__name__}: "
                f"{exc}"
            ),
            file=sys.stderr,
        )

        sys.exit(1)