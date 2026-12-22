"""pytest tests for Stage 7 - acceptance and regression coverage (AT29, REG01-REG05)."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import re
import struct
import sys
import types
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build
from admin_worker.app import AdminAPI
from admin_worker.audit import AuditLog
from admin_worker.auth import AdminConfig
from admin_worker.gallery_media import GalleryService, LocalGalleryStorage

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEPLOY_BASE = "https://deploy-check.example"
PAGE_SLUGS = [
    "",
    "about",
    "ministries",
    "sermons",
    "programmes",
    "events",
    "give",
    "contact",
]
HIS_TOUCH_ID = "his-touch-worship-experience-2026"

GALLERY_EVENT = "event-one"
GALLERY_EDITOR = "editor@example.test"
GALLERY_APPROVER = "approver@example.test"
GALLERY_ADMIN = "admin@example.test"
GALLERY_ROLE_MAP = {
    GALLERY_EDITOR: "media_editor",
    GALLERY_APPROVER: "content_approver",
    GALLERY_ADMIN: "administrator",
}
GALLERY_CSRF_SECRET = "stage7-csrf-secret-0123456789abcdef"
GALLERY_SOURCE_REVISION = "rev-1"
GALLERY_T0 = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, value: datetime = GALLERY_T0) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


def png(width: int = 2, height: int = 2, color: int = 1) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    row = b"\x00" + bytes([color % 256, (color * 3) % 256, (color * 7) % 256]) * width
    raw = row * height
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def image_items(prefix: str, count: int = 2, *, color: int = 20) -> list[dict]:
    return [
        {
            "path": f"assets/images/events/{prefix}-{index}.png",
            "alt": f"{prefix} image {index}",
            "layout": "portrait",
            "data": png(2, 2, color + index),
        }
        for index in range(count)
    ]


def replacement_payload(active_sha: str, items: list[dict]) -> dict:
    return {
        "event_id": GALLERY_EVENT,
        "expected_manifest_sha256": active_sha,
        "expected_source_revision": GALLERY_SOURCE_REVISION,
        "expected_image_count": len(items),
        "images": [
            {
                "path": item["path"],
                "alt": item["alt"],
                "layout": item["layout"],
                "data_base64": base64.b64encode(item["data"]).decode("ascii"),
            }
            for item in items
        ],
    }


def make_gallery_harness(root: Path) -> dict:
    clock = Clock()
    audit = AuditLog(clock=clock)
    storage = LocalGalleryStorage(root / "gallery", private_backups_enabled=True)
    service = GalleryService(
        storage,
        audit=audit,
        clock=clock,
        max_file_bytes=5000,
        max_total_bytes=50000,
        max_dimension=1000,
    )
    cfg = AdminConfig(
        environment="local",
        auth_mode="mock",
        role_map=GALLERY_ROLE_MAP,
        csrf_secret=GALLERY_CSRF_SECRET,
        source_revision=GALLERY_SOURCE_REVISION,
        clock=clock,
    )
    api = AdminAPI(
        cfg,
        audit=audit,
        gallery=service,
        environ={"ADMIN_ENV": "local"},
    )
    return {
        "clock": clock,
        "audit": audit,
        "storage": storage,
        "service": service,
        "api": api,
    }


def seed_gallery_event(service: GalleryService) -> dict:
    return service.initialize_event(
        GALLERY_EVENT,
        poster_path="assets/images/events/poster.png",
        poster_alt="Event poster",
        poster_data=png(2, 2, 1),
        gallery=[
            {
                "path": "assets/images/events/old-one.png",
                "alt": "Old one",
                "layout": "portrait",
                "data": png(2, 2, 2),
            },
            {
                "path": "assets/images/events/old-two.png",
                "alt": "Old two",
                "layout": "wide",
                "data": png(2, 2, 3),
            },
        ],
        source_revision=GALLERY_SOURCE_REVISION,
    )


def gallery_session(api: AdminAPI, email: str) -> str:
    response = api.handle("POST", "/admin/session", {"X-Mock-Email": email})
    assert response.status == 200, response.body
    return response.body["csrf_token"]


def gallery_post(
    api: AdminAPI,
    email: str,
    csrf: str,
    path: str,
    payload: dict,
) -> object:
    return api.handle(
        "POST",
        path,
        {"X-Mock-Email": email, "X-CSRF-Token": csrf},
        json.dumps(payload).encode("utf-8"),
    )


def active_bytes(storage: LocalGalleryStorage, current: dict) -> dict[str, bytes]:
    manifest = current["manifest"]
    paths = [manifest["poster"], *[item["image"] for item in manifest["gallery"]]]
    return {
        path: storage.read_version_file(GALLERY_EVENT, current["version"], path)
        for path in paths
    }


def snapshot_tree(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


@pytest.fixture
def built_site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(build, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(build, "DIST_DIR", tmp_path / "dist")
    monkeypatch.setenv("SITE_BASE_URL", DEPLOY_BASE + "/")
    build.build()
    return tmp_path / "dist"


def test_AT29_rollback_rehearsal_restores_known_good_manifest_and_build_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(build, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(build, "DIST_DIR", tmp_path / "dist")
    monkeypatch.setenv("SITE_BASE_URL", DEPLOY_BASE)
    build.build()
    known_good_build = snapshot_tree(build.DIST_DIR)
    assert known_good_build

    (build.DIST_DIR / "index.html").write_text(
        "partial failed deployment",
        encoding="utf-8",
    )
    (build.DIST_DIR / "sitemap.xml").unlink()
    assert snapshot_tree(build.DIST_DIR) != known_good_build

    build.build()
    assert snapshot_tree(build.DIST_DIR) == known_good_build

    harness = make_gallery_harness(tmp_path / "rollback")
    storage = harness["storage"]
    service = harness["service"]
    api = harness["api"]
    audit = harness["audit"]

    seed = seed_gallery_event(service)
    original_sha = seed["manifest_sha256"]
    original_bytes = active_bytes(storage, service.current_manifest(GALLERY_EVENT))

    new_items = image_items("new", 2, color=30)
    csrf = gallery_session(api, GALLERY_EDITOR)
    created = gallery_post(
        api,
        GALLERY_EDITOR,
        csrf,
        "/admin/gallery/replacements",
        replacement_payload(original_sha, new_items),
    )
    assert created.status == 201, created.body
    request_id = created.body["replacement"]["id"]

    csrf = gallery_session(api, GALLERY_APPROVER)
    approved = gallery_post(
        api,
        GALLERY_APPROVER,
        csrf,
        f"/admin/gallery/replacements/{request_id}/approve",
        {"event_id": GALLERY_EVENT},
    )
    assert approved.status == 200, approved.body

    csrf = gallery_session(api, GALLERY_EDITOR)
    published = gallery_post(
        api,
        GALLERY_EDITOR,
        csrf,
        f"/admin/gallery/replacements/{request_id}/publish",
        {"event_id": GALLERY_EVENT},
    )
    assert published.status == 200, published.body
    published_sha = published.body["manifest_sha256"]
    published_manifest = service.current_manifest(GALLERY_EVENT)
    published_bytes = active_bytes(storage, published_manifest)
    assert published_manifest["version"] == "v2"

    invalid = dict(
        image_items("invalid", 1)[0],
        path="assets/images/events/evil.jpg",
        data=b"not-an-image",
    )
    csrf = gallery_session(api, GALLERY_EDITOR)
    failed = gallery_post(
        api,
        GALLERY_EDITOR,
        csrf,
        "/admin/gallery/replacements",
        replacement_payload(published_sha, [invalid]),
    )
    assert failed.status == 422, failed.body
    assert failed.body["error"]["code"] == "gallery_validation_failed"
    assert service.current_manifest(GALLERY_EVENT)["manifest_sha256"] == published_sha
    assert active_bytes(storage, service.current_manifest(GALLERY_EVENT)) == published_bytes

    csrf = gallery_session(api, GALLERY_ADMIN)
    rolled_back = gallery_post(
        api,
        GALLERY_ADMIN,
        csrf,
        "/admin/gallery/rollback",
        {"event_id": GALLERY_EVENT, "expected_manifest_sha256": published_sha},
    )
    assert rolled_back.status == 200, rolled_back.body
    assert rolled_back.body["rollback"]["manifest_sha256"] == original_sha

    restored = service.current_manifest(GALLERY_EVENT)
    assert restored["version"] == "v1"
    assert restored["rollback_version"] == "v2"
    assert restored["manifest_sha256"] == original_sha
    assert active_bytes(storage, restored) == original_bytes
    state = storage.load_state(GALLERY_EVENT)
    assert state["active_version"] == "v1"
    assert state["rollback_version"] == "v2"
    assert audit.entries[-1].action == "gallery_rolled_back"
    assert audit.verify() is True


def test_REG01_full_site_build_preserves_navbar_theme_switcher_and_mobile_navigation(
    built_site: Path,
):
    expected_pages = [
        ("index.html", "home"),
        ("about/index.html", "about"),
        ("ministries/index.html", "ministries"),
        ("sermons/index.html", "sermons"),
        ("programmes/index.html", "programmes"),
        ("events/index.html", "events"),
        ("give/index.html", "give"),
        ("contact/index.html", "contact"),
    ]

    for relative_path, current_page in expected_pages:
        path = built_site / relative_path
        assert path.exists(), relative_path
        html = path.read_text(encoding="utf-8")
        assert '<html lang="en">' in html
        assert "data-site-header" in html
        assert 'class="site-header"' in html
        assert 'aria-label="Primary navigation"' in html
        assert 'id="primary-navigation"' in html
        assert "data-navigation" in html
        assert 'data-open="false"' in html
        assert "data-nav-toggle" in html
        assert 'aria-controls="primary-navigation"' in html
        assert "nav-shell header-inner nav-pill" in html
        assert "data-theme-switcher" in html
        assert 'aria-label="Colour theme"' in html
        assert 'class="theme-switch"' in html
        assert "data-theme-thumb" not in html
        assert "theme-switch-thumb" not in html
        assert html.count('data-theme-option="system"') == 1
        assert html.count('data-theme-option="light"') == 1
        assert html.count('data-theme-option="dark"') == 1
        assert html.count('data-theme-choice="system"') == 1
        assert html.count('data-theme-choice="light"') == 1
        assert html.count('data-theme-choice="dark"') == 1
        assert html.count("<svg") >= 3
        assert 'aria-label="Light theme"' in html
        assert 'aria-label="System theme"' in html
        assert 'aria-label="Dark theme"' in html
        assert 'title="Light theme"' in html
        assert 'title="System theme"' in html
        assert 'title="Dark theme"' in html
        assert 'aria-pressed="true"' in html
        assert "Watch Live ↗" in html
        assert html.count("site-nav__live") == 1
        assert html.count("site-header__live") == 1
        assert html.count('aria-current="page"') == 1
        assert "document.documentElement.dataset.themeMode" in html
        assert "/assets/css/main.css" in html
        assert "/assets/js/main.js" in html
        assert current_page in html

    home_html = (built_site / "index.html").read_text(encoding="utf-8")
    assert "home-hero-card__inner" in home_html
    assert "home-live-banner__emblem" in home_html
    assert "home-live-times" in home_html
    assert "Sunday" in home_html
    assert "Wednesday" in home_html

    css = (built_site / "assets" / "css" / "main.css").read_text(encoding="utf-8")
    assert "background: transparent !important;" in css
    assert "border: none !important;" in css
    assert "max-width: 1180px" in css
    assert "gap: 16px" in css
    assert "border-radius: 20px" in css
    assert "border-radius: 999px" in css
    assert "padding: 10px 14px 10px 18px" in css
    assert "backdrop-filter: blur(16px)" in css
    assert "-webkit-backdrop-filter: blur(16px)" in css
    assert "rgba(18, 20, 27, 0.82)" in css
    assert "rgba(255, 255, 255, 0.88)" in css
    assert "rgba(255, 255, 255, 0.14)" in css
    assert "rgba(15, 23, 42, 0.12)" in css
    assert "box-shadow: 0 12px 32px rgba(0, 0, 0, 0.45);" in css
    assert "box-shadow: 0 10px 28px rgba(15, 23, 42, 0.08);" in css
    assert "top: 14px" in css
    assert "padding: 0 16px" in css
    assert ".theme-switch-thumb" not in css
    assert "[data-theme-choice]" in css
    assert "background: rgba(255, 255, 255, 0.08);" in css
    assert "background: rgba(15, 23, 42, 0.07);" in css
    assert "background: var(--accent);" in css
    assert "box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35);" in css
    assert "box-shadow: 0 2px 6px rgba(15, 23, 42, 0.15);" in css
    assert "main > section" in css
    assert "width: calc(100% - 32px);" in css
    assert "margin: 24px auto;" in css
    assert "padding: clamp(24px, 4vw, 44px);" in css
    assert "border-radius: 26px;" in css
    assert "rgba(24, 26, 34, 0.78)" in css
    assert "rgba(255, 255, 255, 0.94);" in css
    assert ".home-hero-card__inner" in css
    assert "padding: 24px;" in css
    assert "background: rgba(255, 255, 255, 0.03);" in css
    assert "prefers-reduced-motion: reduce" in css

    responsive_css = (built_site / "assets" / "css" / "responsive.css").read_text(
        encoding="utf-8"
    )
    assert ".site-header__inner" not in responsive_css
    assert ".section {\n        padding-block:" not in responsive_css

    js = (built_site / "assets" / "js" / "main.js").read_text(encoding="utf-8")
    for token in (
        "[data-theme-option]",
        "[data-theme-choice]",
        "[data-theme-switcher]",
        "drc-theme",
        "validThemeModes",
        '"system"',
        '"light"',
        '"dark"',
        "[data-nav-toggle]",
        "[data-navigation]",
        "aria-expanded",
        "prefers-color-scheme: dark",
    ):
        assert token in js
    assert "--theme-thumb-x" not in js


def load_sync_module(monkeypatch: pytest.MonkeyPatch):
    fake_yt_dlp = types.ModuleType("yt_dlp")
    fake_yt_dlp.YoutubeDL = object
    monkeypatch.setitem(sys.modules, "yt_dlp", fake_yt_dlp)
    path = PROJECT_ROOT / "scripts" / "sync_youtube_sermons.py"
    spec = importlib.util.spec_from_file_location("stage7_sync_youtube_sermons", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_REG02_youtube_sync_pipeline_and_56_record_sermon_baseline_remain_functional(
    monkeypatch: pytest.MonkeyPatch,
):
    sync = load_sync_module(monkeypatch)
    assert sync.CHANNEL_STREAMS_URL == "https://www.youtube.com/@divineriverchurch/streams"
    assert sync.MIN_DURATION_SECONDS == 48 * 60
    assert sync.format_duration(2880) == "48:00"
    assert sync.format_duration(3661) == "1:01:01"
    assert sync.normalise_date({"release_date": "20261025"}) == "2026-10-25"
    assert sync.normalise_date({"upload_date": "20261024"}) == "2026-10-24"

    assert sync.is_finished_stream({"live_status": "was_live"}) is True
    assert sync.is_finished_stream({"was_live": True, "is_live": False}) is True
    assert sync.is_finished_stream({"live_status": "post_live"}) is False
    assert sync.is_finished_stream({"live_status": "is_live", "is_live": True}) is False

    assert sync.qualifying_sermon({"live_status": "was_live", "duration": 2880}, 2880) == (
        True,
        "qualifies",
    )
    assert sync.qualifying_sermon({"live_status": "was_live", "duration": 2879}, 2880)[0] is False
    assert sync.qualifying_sermon({"live_status": "post_live", "duration": 3600}, 2880)[0] is False
    assert sync.qualifying_sermon({"live_status": "was_live"}, 2880)[0] is False

    existing = {
        "id": "manual-id",
        "youtube_id": "dQw4w9WgXcQ",
        "published": False,
        "manual_field": "keep",
    }
    record = sync.build_sermon_record(
        {
            "id": "dQw4w9WgXcQ",
            "title": "Test Sermon",
            "duration": 3600,
            "release_date": "20261025",
        },
        existing,
    )
    assert record["id"] == "manual-id"
    assert record["published"] is False
    assert record["manual_field"] == "keep"
    assert record["date"] == "2026-10-25"
    assert record["duration_display"] == "1:00:00"
    assert record["thumbnail"] == "assets/images/sermons/dQw4w9WgXcQ.jpg"
    assert record["youtube_url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

    new_record = sync.build_sermon_record(
        {
            "id": "abcdefghijk",
            "title": "New Sermon",
            "duration": 3000,
            "upload_date": "20261024",
        },
        None,
    )
    assert new_record["id"] == "youtube-abcdefghijk"
    assert new_record["published"] is True

    data = sync.load_sermons()
    sermons = data["sermons"]
    assert len(sermons) == 56
    assert len({sermon["id"] for sermon in sermons}) == 56
    assert len({sermon["youtube_id"] for sermon in sermons}) == 56
    assert all(sermon["published"] is True for sermon in sermons)
    assert all(
        (PROJECT_ROOT / "src" / sermon["thumbnail"]).is_file()
        for sermon in sermons
    )
    assert len(sync.existing_sermon_lookup(sermons)) == 56

    site_data = build.load_all_data()
    build.validate_all_data(site_data)
    assert len(site_data["sermons"]["sermons"]) == 56


def test_REG03_his_touch_poster_gallery_featured_guests_and_external_links_intact(
    built_site: Path,
):
    data = build.load_all_data()
    build.validate_all_data(data)
    event = next(
        item for item in data["events"]["events"] if item["id"] == HIS_TOUCH_ID
    )
    assert event["title"] == "His Touch Worship Experience 2026"
    assert event["date"] == "2026-10-25"
    assert event["published"] is True
    assert event["featuring"] == ["HISTOUCH Team", "Organic Worship"]

    media = event["media"]
    poster = "assets/images/events/2026-10-19 20.36.21.jpeg"
    gallery = [
        "assets/images/events/2026-10-19 at 20.36.22 (2).jpeg",
        "assets/images/events/2026-10-19 at 20.36.22 (3).jpeg",
        "assets/images/events/2026-10-19 at 20.36.22.jpeg",
        "assets/images/events/2026-10-19 at 20.36.21.jpeg",
        "assets/images/events/2026-10-19 at 20.36.22 (1).jpeg",
        "assets/images/events/2026-10-19 at 20.36.22 (4).jpeg",
    ]
    assert media["poster"] == poster
    assert [item["image"] for item in media["gallery"]] == gallery
    assert len(media["gallery"]) == 6
    assert all(item["alt"].strip() for item in media["gallery"])
    assert all(item["layout"] in {"portrait", "wide"} for item in media["gallery"])

    for relative in [poster, *gallery]:
        assert (PROJECT_ROOT / "src" / relative).is_file()
        assert (built_site / relative).is_file()

    assert event["external_links"] == {
        "tiktok": {
            "label": "Follow HISTOUCH on TikTok",
            "url": "https://www.tiktok.com/@histouch3worship",
        }
    }

    html = (built_site / "events" / "index.html").read_text(encoding="utf-8")
    for token in (
        "His Touch Worship Experience 2026",
        "Featured Guests",
        "HISTOUCH Team",
        "Organic Worship",
        "Follow HISTOUCH on TikTok",
        "https://www.tiktok.com/@histouch3worship",
        poster,
        *gallery,
    ):
        assert token in html
    assert "event-card--previous" in html


def test_REG04_deployment_metadata_propagates_site_base_url(built_site: Path):
    expected_urls = [
        f"{DEPLOY_BASE}/" if slug == "" else f"{DEPLOY_BASE}/{slug}/"
        for slug in PAGE_SLUGS
    ]

    sitemap = (built_site / "sitemap.xml").read_text(encoding="utf-8")
    locs = re.findall(r"<loc>(.*?)</loc>", sitemap)
    assert locs == expected_urls
    assert "localhost" not in sitemap

    robots = (built_site / "robots.txt").read_text(encoding="utf-8")
    assert "User-agent: *" in robots
    assert "Allow: /" in robots
    assert f"Sitemap: {DEPLOY_BASE}/sitemap.xml" in robots
    assert "localhost" not in robots

    for slug, expected_url in zip(PAGE_SLUGS, expected_urls):
        relative_path = "index.html" if slug == "" else f"{slug}/index.html"
        html = (built_site / relative_path).read_text(encoding="utf-8")
        matches = re.findall(
            r'<link\s+rel="canonical"\s+href="([^"]+)"\s*>',
            html,
        )
        assert matches == [expected_url], relative_path
        assert "localhost" not in html

    not_found = (built_site / "404.html").read_text(encoding="utf-8")
    assert 'rel="canonical"' not in not_found


def test_REG05_full_dist_scan_has_no_secrets_private_drafts_or_staff_allowlists(
    built_site: Path,
):
    forbidden = [
        b"SECRET-DRAFT-MARKER",
        b"editor@example.test",
        b"approver@example.test",
        b"admin@example.test",
        b"@example.test",
        b"ADMIN_ROLE_MAP",
        b"ADMIN_CSRF_SECRET",
        b"ADMIN_GITHUB_REPOSITORY",
        b"ADMIN_ALLOWED_ORIGIN",
        b"CF_ACCESS_TEAM_DOMAIN",
        b"CF_ACCESS_AUDIENCE",
        b"Cf-Access-Jwt-Assertion",
        b"GITHUB_APP_ID",
        b"GITHUB_APP_INSTALLATION_ID",
        b"GITHUB_APP_PRIVATE_KEY",
        b"BEGIN PRIVATE KEY",
        b"BEGIN RSA PRIVATE KEY",
        b"admin_worker",
        b"draft_submitted",
        b"events_2026",
        b"staging/import_report",
    ]

    files = [path for path in built_site.rglob("*") if path.is_file()]
    assert files
    relative_paths = {
        path.relative_to(built_site).as_posix()
        for path in files
    }
    assert not any(
        path == "admin" or path.startswith("admin/")
        for path in relative_paths
    )
    assert not any(
        path.endswith((".py", ".json", ".md", ".csv"))
        for path in relative_paths
    )

    for path in files:
        raw = path.read_bytes()
        for marker in forbidden:
            assert marker not in raw, f"{marker!r} leaked into {path.relative_to(built_site)}"

    assert "Divine River Church" in (built_site / "index.html").read_text(encoding="utf-8")
    assert not (built_site / "assets" / "data").exists()
