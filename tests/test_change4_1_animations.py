from __future__ import annotations

from pathlib import Path

import pytest

import build


PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def built_site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(build, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(build, "DIST_DIR", tmp_path / "dist")
    monkeypatch.setenv("SITE_BASE_URL", "https://divineriverchurch.org/")
    build.build()
    return tmp_path / "dist"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_C4_home_core_sections_thanksgiving_and_countdown_stay_intact(
    built_site: Path,
) -> None:
    html = read(built_site / "index.html")

    assert 'class="home-hero"' in html
    assert "Worship With Us" in html
    assert 'class="home-countdown-card"' in html
    assert "COMING UP NEXT" in html

    assert 'data-thanksgiving-lightbox' in html
    assert html.count('data-thanksgiving-photo') >= 11


def test_C4_bible_artwork_static_fallback_is_outside_hero_without_video(
    built_site: Path,
) -> None:
    html = read(built_site / "index.html")

    hero_end = html.index('class="home-hero"')
    artwork_start = html.index("bible-artwork__svg")
    life_start = html.index("Life at Divine River Church")

    assert artwork_start > hero_end
    assert artwork_start < life_start

    assert 'id="bible-artwork-title"' in html
    assert 'class="bible-artwork__art" aria-hidden="true"' in html

    assert "<video" not in html
    assert "bible-artwork__toggle" not in html
    assert "bible-water.webm" not in html
    assert "bible-artwork/poster.webp" not in html
    assert "/assets/images/bible-artwork" not in html

    assert 'class="section home-section home-vision-mission"' in html
    assert "home-vision-mission__river-divider" in html


def test_C4_event_cards_keep_accessible_expand_collapse_and_carousel(
    built_site: Path,
) -> None:
    html = read(built_site / "events" / "index.html")

    assert 'class="event-card__expanded"' in html
    assert 'class="event-card__expanded-inner"' in html
    assert 'aria-controls="event-details-' in html
    assert 'id="event-details-' in html
    assert 'aria-expanded="false"' in html
    assert "data-event-close" in html
    assert "data-event-carousel" in html
    assert "data-event-carousel-track" in html


def test_C4_css_contains_calm_motion_and_limited_river_animations(
    built_site: Path,
) -> None:
    css = read(built_site / "assets/css/main.css")

    assert ".home-vision-mission.reveal" in css
    assert "transition-duration: 700ms" in css

    zoom_pos = css.index("scale(1.03)")
    zoom_prefix = css[max(0, zoom_pos - 3000) : zoom_pos]
    assert "@media (hover: hover) and (pointer: fine)" in zoom_prefix

    assert "translateY(-3px)" in css
    sermon_pos = css.index("translateY(-3px)")
    assert ".sermon-card" in css[max(0, sermon_pos - 3000) : sermon_pos]

    assert "grid-template-rows: 0fr" in css
    assert "grid-template-rows: 1fr" in css
    assert "250ms ease" in css
    assert ".event-card__expanded-inner" in css

    assert css.count("animation: c4-bible-river-drift") == 1
    assert css.count("animation: c4-section-divider-drift") == 1
    assert "animation: c4-" in css

    countdown_river_pos = css.index(".home-countdown-card__river")
    countdown_ruler = css[countdown_river_pos : countdown_river_pos + 1200]
    assert "animation:" not in countdown_ruler

    assert ".site-nav" in css
    assert "[data-open=\"true\"]" in css
    assert "opacity: 0" in css
    assert "visibility: hidden" in css
    assert "translate3d(0, -8px, 0)" in css

    assert "transition-duration: 200ms" in css
    assert ".button," in css
    assert "background-color" in css
    assert "border-color" in css
    assert "color" in css


def test_C4_reduced_motion_and_no_js_fallbacks_are_present(
    built_site: Path,
) -> None:
    css = read(built_site / "assets/css/main.css")
    html = read(built_site / "index.html")

    assert "@media (prefers-reduced-motion: reduce)" in css
    assert ".reveal {" in css
    assert "opacity: 1 !important" in css
    assert "transform: none !important" in css
    assert "animation: none !important" in css
    assert ".event-card__expanded" in css
    assert "transition: none !important" in css

    assert "<noscript>" in html
    assert ".nav-toggle" in html
    assert "display: none !important" in html


def test_C4_main_js_has_single_nav_and_reveal_observers_and_artwork_policy(
    built_site: Path,
) -> None:
    js = read(built_site / "assets/js/main.js")

    assert js.count("navToggle.addEventListener(") == 1
    assert js.count("const revealObserver = new IntersectionObserver") == 1
    assert js.count("const revealTargets") == 1
    assert js.count("revealObserver.observe(target)") == 1

    assert "getBibleArtworkPlaybackPolicy" in js
    assert "reduceBibleArtworkState" in js
    assert "bibleArtworkApi" in js
    assert "if (!video) {" in js
    assert "manual-pause" in js
    assert "webm-error" in js