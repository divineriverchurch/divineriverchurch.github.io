from __future__ import annotations

import copy
import json
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

import build


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
BRANDING_DIR = SRC_DIR / "assets" / "images" / "branding"
BASE_URL = "https://divineriverchurch.org"
SHARE_IMAGE_URL = f"{BASE_URL}/assets/images/branding/og-share.jpg"
HIS_TOUCH_ID = "his-touch-worship-experience-2026"
HIS_TOUCH_POSTER = "assets/images/events/2026-10-19 20.36.21.jpeg"


@pytest.fixture
def built_site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(build, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(build, "DIST_DIR", tmp_path / "dist")
    monkeypatch.setenv("SITE_BASE_URL", BASE_URL + "/")
    build.build()
    return tmp_path / "dist"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def synthetic_event(base: dict) -> dict:
    event = copy.deepcopy(base)
    event_date = datetime.now(ZoneInfo("Africa/Kampala")).date() + timedelta(days=30)
    display_date = (
        f"{event_date.strftime('%A')}, "
        f"{event_date.day} {event_date.strftime('%B %Y')}"
    )
    event.update(
        {
            "id": "c5-placeholder-event",
            "title": "C5 Placeholder Event",
            "summary": "Synthetic event for the C5 placeholder test.",
            "date": event_date.isoformat(),
            "end_date": event_date.isoformat(),
            "display_date": display_date,
            "display_end_date": display_date,
            "sort_order": 0,
        }
    )
    event.pop("media", None)
    event.pop("historical_approved", None)
    return event


def build_with_event(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    event_factory,
) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    shutil.copytree(SRC_DIR, project / "src")

    monkeypatch.setattr(build, "PROJECT_ROOT", project)
    monkeypatch.setattr(build, "SRC_DIR", project / "src")
    monkeypatch.setattr(build, "TEMPLATES_DIR", project / "src" / "templates")
    monkeypatch.setattr(build, "COMPONENTS_DIR", project / "src" / "components")
    monkeypatch.setattr(build, "DATA_DIR", project / "src" / "data")
    monkeypatch.setattr(build, "ASSETS_DIR", project / "src" / "assets")
    monkeypatch.setattr(
        build,
        "EVENT_POLICY_PATH",
        project / "src" / "data" / "event_policy.json",
    )
    monkeypatch.setattr(build, "DIST_DIR", project / "dist")
    monkeypatch.setenv("SITE_BASE_URL", BASE_URL)

    events_path = project / "src" / "data" / "events.json"
    data = json.loads(events_path.read_text(encoding="utf-8"))
    event = event_factory(copy.deepcopy(data["events"][0]))
    data["events"].append(event)
    events_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    build.build()
    return project / "dist"


def test_C5_branding_asset_inventory_and_formats() -> None:
    expected = {
        "favicon.ico": ("ICO", (48, 48), "RGBA"),
        "favicon-32x32.png": ("PNG", (32, 32), "RGBA"),
        "icon-192x192.png": ("PNG", (192, 192), "RGBA"),
        "apple-touch-icon.png": ("PNG", (180, 180), "RGB"),
        "og-share.jpg": ("JPEG", (1200, 630), "RGB"),
    }

    for filename, (image_format, size, mode) in expected.items():
        path = BRANDING_DIR / filename
        assert path.is_file(), filename
        with Image.open(path) as image:
            assert image.format == image_format
            assert image.size == size
            assert image.mode == mode
            assert not image.getexif()
            assert "exif" not in image.info

    with Image.open(BRANDING_DIR / "favicon.ico") as icon:
        assert icon.info.get("sizes", set()) == {
            (16, 16),
            (32, 32),
            (48, 48),
        }

    with Image.open(BRANDING_DIR / "og-share.jpg") as share:
        assert 100_000 <= (BRANDING_DIR / "og-share.jpg").stat().st_size <= 256_000
        assert share.size == (1200, 630)

    assert (SRC_DIR / "assets" / "images" / "branding" / "divine-river-church-logo.png").is_file()


def test_C5_root_favicon_and_all_page_social_metadata(built_site: Path) -> None:
    root_favicon = built_site / "favicon.ico"
    assert root_favicon.read_bytes() == (BRANDING_DIR / "favicon.ico").read_bytes()
    with Image.open(root_favicon) as icon:
        assert icon.format == "ICO"
        assert icon.info.get("sizes", set()) == {
            (16, 16),
            (32, 32),
            (48, 48),
        }

    expected_pages = [
        ("index.html", "/", "Home | Divine River Church"),
        ("about/index.html", "/about/", "About | Divine River Church"),
        (
            "ministries/index.html",
            "/ministries/",
            "Ministries | Divine River Church",
        ),
        ("sermons/index.html", "/sermons/", "Sermons | Divine River Church"),
        (
            "programmes/index.html",
            "/programmes/",
            "Programmes | Divine River Church",
        ),
        ("events/index.html", "/events/", "Events | Divine River Church"),
        ("give/index.html", "/give/", "Give | Divine River Church"),
        ("contact/index.html", "/contact/", "Contact | Divine River Church"),
    ]

    for relative, path, title in expected_pages:
        html = read(built_site / relative)
        canonical = f"{BASE_URL}{path}"
        assert f'rel="canonical"\n        href="{canonical}"' in html
        assert f'<meta property="og:title" content="{title}">' in html
        assert f'<meta property="og:url" content="{canonical}">' in html
        assert f'<meta property="og:image" content="{SHARE_IMAGE_URL}">' in html
        assert 'property="og:image:width" content="1200"' in html
        assert 'property="og:image:height" content="630"' in html
        assert 'name="twitter:card" content="summary_large_image"' in html
        assert f'<meta name="twitter:image" content="{SHARE_IMAGE_URL}">' in html
        assert 'name="twitter:image:alt"' in html
        assert "localhost" not in html.lower()

        for asset in (
            "favicon.ico",
            "favicon-32x32.png",
            "icon-192x192.png",
            "apple-touch-icon.png",
        ):
            assert f"/assets/images/branding/{asset}?v=" in html

    not_found = read(built_site / "404.html")
    assert 'rel="canonical"' not in not_found
    assert 'property="og:url"' not in not_found
    assert f'<meta property="og:image" content="{SHARE_IMAGE_URL}">' in not_found
    assert "localhost" not in not_found.lower()


def test_C5_missing_poster_uses_logo_placeholder_and_keeps_his_touch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dist = build_with_event(
        tmp_path,
        monkeypatch,
        lambda base: synthetic_event(base),
    )

    events_html = read(dist / "events" / "index.html")
    home_html = read(dist / "index.html")

    assert events_html.count("data-event-poster-placeholder") == 1
    assert "event-card__placeholder-logo" in events_html
    assert "Event poster coming soon" in events_html
    assert "No event poster has been published." in events_html
    assert "assets/images/branding/divine-river-church-logo.png?v=" in events_html
    assert HIS_TOUCH_POSTER in events_html
    assert f'id="{HIS_TOUCH_ID}"' in events_html

    assert home_html.count("data-home-event-poster-placeholder") == 1
    assert "home-event-card__placeholder-logo" in home_html
    assert "Event poster coming soon" in home_html
    assert "assets/images/branding/divine-river-church-logo.png?v=" in home_html
    assert "home-event-card__image" not in home_html


def test_C5_valid_poster_removes_placeholder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def with_poster(base: dict) -> dict:
        event = synthetic_event(base)
        event["media"] = {
            "poster": HIS_TOUCH_POSTER,
            "poster_alt": "C5 placeholder event poster",
            "gallery": [],
        }
        return event

    dist = build_with_event(tmp_path, monkeypatch, with_poster)
    events_html = read(dist / "events" / "index.html")
    home_html = read(dist / "index.html")

    assert "data-event-poster-placeholder" not in events_html
    assert "data-home-event-poster-placeholder" not in home_html
    assert "event-card__placeholder-logo" not in events_html
    assert "home-event-card__placeholder-logo" not in home_html
    assert f'src="/{HIS_TOUCH_POSTER}"' in events_html
    assert f'src="/{HIS_TOUCH_POSTER}"' in home_html
    assert "home-event-card__image" in home_html


def test_C5_broken_configured_poster_still_fails_build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def with_broken_poster(base: dict) -> dict:
        event = synthetic_event(base)
        event["media"] = {
            "poster": "assets/images/events/missing-c5-poster.jpg",
            "poster_alt": "Broken C5 poster",
            "gallery": [],
        }
        return event

    with pytest.raises(build.BuildValidationError, match="does not exist"):
        build_with_event(tmp_path, monkeypatch, with_broken_poster)


def test_C5_lightbox_loader_is_lightweight_and_clears_on_load_and_error(
    built_site: Path,
) -> None:
    home_html = read(built_site / "index.html")
    css = read(built_site / "assets/css/main.css")
    js = read(built_site / "assets/js/main.js")

    assert 'data-thanksgiving-lightbox-loader' in home_html
    assert "thanksgiving-lightbox__loader-logo" in home_html
    assert "Loading photo..." in home_html
    assert ".thanksgiving-lightbox__loader" in css
    assert ".thanksgiving-lightbox__loader[hidden]" in css
    assert "pointer-events: none" in css
    assert 'imageNode.addEventListener("load", finishLoading)' in js
    assert 'imageNode.addEventListener("error", finishLoading)' in js
    assert "function finishLoading()" in js
    assert "setLoaderVisible(false)" in js
    assert "setLoaderVisible(true)" in js


def test_C5_mobile_nav_has_visible_label_and_accessible_closed_state(
    built_site: Path,
) -> None:
    home_html = read(built_site / "index.html")
    css = read(built_site / "assets/css/main.css")
    js = read(built_site / "assets/js/main.js")

    nav_start = home_html.index('id="primary-navigation"')
    nav_end = home_html.index("</nav>", nav_start)
    nav_html = home_html[nav_start:nav_end]
    links = [
        "Home",
        "About",
        "Ministries",
        "Sermons",
        "Programmes",
        "Events",
        "Give",
        "Contact",
    ]
    rendered_links = [
        label.strip()
        for label in re.findall(
            r'<a\b[^>]*class="site-nav__link[^"]*"[^>]*>(.*?)</a>',
            nav_html,
            flags=re.DOTALL,
        )
    ]
    assert rendered_links == links

    assert 'data-nav-toggle-label' in home_html
    assert ">Menu</span>" in home_html
    assert 'aria-label="Open navigation"' in home_html
    assert ".nav-toggle__label" in css
    assert ".nav-toggle {" in css
    assert "min-width: 44px" in css
    assert "max-height: calc(100dvh - 6rem)" in css
    assert "overflow-y: auto" in css

    assert 'navToggle.querySelector(\n            "[data-nav-toggle-label]"\n        )' in js
    assert 'label.textContent = open\n                ? "Close"\n                : "Menu";' in js
    assert "navigation.inert = !keepFocusable" in js
    assert 'navigation.setAttribute("aria-hidden", "true")' in js
    assert 'document.addEventListener(\n            "click"' in js
    assert 'event.key === "Escape"' in js
    assert "navToggle.focus()" in js
    assert js.count("navToggle.addEventListener(") == 1


def test_C5_no_raw_photo_folders_or_unrelated_assets_in_dist(built_site: Path) -> None:
    files = [path for path in built_site.rglob("*") if path.is_file()]
    assert files
    for path in files:
        relative = path.relative_to(built_site).as_posix()
        assert "divine_pics_full" not in relative
        assert "divine_pics_summary" not in relative
        assert "bible-artwork" not in relative
        assert "bible-water.webm" not in relative

    live_events = json.loads(
        (SRC_DIR / "data" / "events.json").read_text(encoding="utf-8")
    )
    his_touch = next(
        event for event in live_events["events"] if event["id"] == HIS_TOUCH_ID
    )
    assert his_touch["media"]["poster"] == HIS_TOUCH_POSTER
