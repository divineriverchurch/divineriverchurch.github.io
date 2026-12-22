#!/usr/bin/env python3
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build

PRODUCTION_URL = "https://divineriverchurch.org"
DEVELOPMENT_URL = "http://localhost:8001"
EXPECTED_HEADERS = {
    "/*": [
        "X-Content-Type-Options: nosniff",
        "Referrer-Policy: strict-origin-when-cross-origin",
        "X-Frame-Options: DENY",
    ],
    "/*.html": ["Cache-Control: public, max-age=0, must-revalidate"],
    "/": ["Cache-Control: public, max-age=0, must-revalidate"],
    "/assets/*": [
        "Cache-Control: public, max-age=86400, stale-while-revalidate=604800"
    ],
}


def test_WP7_development_url_warning_uses_resolved_base_url(monkeypatch):
    monkeypatch.setattr(build, "warnings", [])
    monkeypatch.setenv("SITE_BASE_URL", DEVELOPMENT_URL)

    assert build.resolve_base_url({}) == DEVELOPMENT_URL
    assert build.warnings == [
        "Using development SITE_BASE_URL "
        f"'{DEVELOPMENT_URL}'. "
        "Set SITE_BASE_URL before production build."
    ]

    monkeypatch.setattr(build, "warnings", [])
    monkeypatch.setenv("SITE_BASE_URL", PRODUCTION_URL)
    assert build.resolve_base_url({}) == PRODUCTION_URL
    assert build.warnings == []


def test_WP7_release_build_metadata_and_rendered_pages(
    tmp_path: Path,
    monkeypatch,
):
    monkeypatch.setattr(build, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(build, "DIST_DIR", tmp_path / "dist")
    monkeypatch.setenv("BUILD_NOW", "2026-12-22T12:00:00+03:00")

    for base_url in (PRODUCTION_URL, DEVELOPMENT_URL):
        monkeypatch.setenv("SITE_BASE_URL", base_url)
        monkeypatch.setattr(build, "warnings", [])
        build.build()

        dist = build.DIST_DIR
        assert dist == tmp_path / "dist"
        assert (dist / "sitemap.xml").is_file()
        assert (dist / "robots.txt").is_file()
        assert (dist / "_headers").is_file()

        if base_url == DEVELOPMENT_URL:
            assert any(
                f"'{DEVELOPMENT_URL}'" in warning
                for warning in build.warnings
            )

        for page in build.PAGES:
            relative = (
                "index.html"
                if not page["slug"]
                else f"{page['slug']}/index.html"
            )
            html = (dist / relative).read_text(encoding="utf-8")
            expected_url = (
                f"{base_url}/"
                if not page["slug"]
                else f"{base_url}/{page['slug']}/"
            )

            canonical = re.findall(
                r'<link\s+rel="canonical"\s+href="([^"]+)"\s*>',
                html,
            )
            assert canonical == [expected_url], relative
            assert "assets/css/main.css?v=" in html, relative
            assert "assets/css/responsive.css?v=" in html, relative
            assert "assets/js/main.js?v=" in html, relative
            assert html.count("site-header__live") == 1, relative
            assert html.count("site-nav__live") == 1, relative

        sitemap = (dist / "sitemap.xml").read_text(encoding="utf-8")
        assert base_url in sitemap
        robots = (dist / "robots.txt").read_text(encoding="utf-8")
        assert f"Sitemap: {base_url}/sitemap.xml" in robots

        headers_text = (dist / "_headers").read_text(encoding="utf-8")
        for rule, header_lines in EXPECTED_HEADERS.items():
            block = headers_text.split(f"{rule}\n", 1)
            assert len(block) == 2, rule
            for header_line in header_lines:
                assert header_line in block[1].split("\n\n", 1)[0]

        css = (dist / "assets" / "css" / "main.css").read_text(encoding="utf-8")
        assert "--color-primary: #2E2B7A;" in css
        assert "--color-primary: #9FB2FF;" in css

        events_html = (dist / "events" / "index.html").read_text(encoding="utf-8")
        upcoming_at = events_html.index("Upcoming Events")
        previous_at = events_html.index("Previous Events")
        his_touch_at = events_html.index("His Touch Worship Experience 2026")
        assert previous_at < his_touch_at
        assert not (upcoming_at < his_touch_at < previous_at)

        home_html = (dist / "index.html").read_text(encoding="utf-8")
        assert "Upcoming events will appear here when they are published." in home_html

        for path in (dist.rglob("*")):
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            assert "Details to follow" not in text, path
            assert "@example.test" not in text, path
            assert "BEGIN PRIVATE KEY" not in text, path
