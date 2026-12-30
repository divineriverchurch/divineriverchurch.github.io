from __future__ import annotations

import copy
import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

import build


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = PROJECT_ROOT / "src" / "data" / "thanksgiving_gallery.json"
GALLERY_ASSETS = PROJECT_ROOT / "src" / "assets" / "images" / "thanksgiving"

EXPECTED_IDS = [
    "1V2A3952",
    "1V2A3459",
    "1V2A3912",
    "1V2A3416",
    "1V2A3539",
    "1V2A3654",
    "1V2A3616",
    "1V2A3554",
    "1V2A3783",
    "1V2A3991",
    "1V2A4088",
]

REQUIRED_PLACEMENTS = {
    "1V2A3952": ["home"],
    "1V2A3459": ["home", "about"],
    "1V2A3912": ["home"],
    "1V2A3416": ["home"],
    "1V2A3539": ["home"],
    "1V2A3654": ["home"],
    "1V2A3616": ["home", "ministries"],
    "1V2A3554": ["home", "ministries"],
    "1V2A3783": ["home", "sermons"],
    "1V2A3991": ["home"],
    "1V2A4088": ["home"],
}

PAGE_PATHS = {
    "home": Path("index.html"),
    "about": Path("about") / "index.html",
    "ministries": Path("ministries") / "index.html",
    "sermons": Path("sermons") / "index.html",
    "programmes": Path("programmes") / "index.html",
    "events": Path("events") / "index.html",
    "give": Path("give") / "index.html",
    "contact": Path("contact") / "index.html",
}

NEUTRAL_FORBIDDEN_TERMS = (
    "pastor",
    "minister",
    "elder",
    "deacon",
    "worship leader",
    "choir director",
    "mr.",
    "mrs.",
    "brother ",
    "sister ",
)


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.thanksgiving_links: list[dict] = []
        self.images: list[dict[str, str]] = []
        self.scripts: dict[str, str] = {}
        self._current_link: dict | None = None
        self._current_script_id: str | None = None
        self._script_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        attr = {
            key.lower(): (value if value is not None else "")
            for key, value in attrs
        }
        self.tags.append((tag, attr))
        if tag == "img":
            self.images.append(attr)
            if self._current_link is not None:
                self._current_link["images"].append(attr)
        if tag == "a" and "data-thanksgiving-photo" in attr:
            record = {"tag": tag, "attrs": attr, "images": []}
            self.thanksgiving_links.append(record)
            self._current_link = record
        if (
            tag == "script"
            and attr.get("id") == "thanksgiving-gallery-data"
        ):
            self._current_script_id = attr["id"]
            self._script_chunks = []

    def handle_data(self, data: str) -> None:
        if self._current_script_id is not None:
            self._script_chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._current_link is not None:
            self._current_link = None
        if (
            tag == "script"
            and self._current_script_id is not None
        ):
            self.scripts[self._current_script_id] = "".join(
                self._script_chunks
            )
            self._current_script_id = None
            self._script_chunks = []

    def trigger_tags(self) -> list[tuple[str, dict[str, str]]]:
        return [
            (tag, attrs)
            for tag, attrs in self.tags
            if "data-thanksgiving-photo" in attrs
        ]


def _parse_page(path: Path) -> tuple[str, PageParser]:
    html = path.read_text(encoding="utf-8")
    parser = PageParser()
    parser.feed(html)
    parser.close()
    return html, parser


def _manifest_photos() -> list[dict]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return manifest["photos"]


def _webp_chunks(data: bytes) -> list[bytes]:
    chunks: list[bytes] = []
    offset = 12
    while offset < len(data):
        fourcc = data[offset:offset + 4]
        size = int.from_bytes(data[offset + 4:offset + 8], "little")
        chunks.append(fourcc)
        offset += 8 + size + (size & 1)
    return chunks


def _expected_gallery_names() -> set[str]:
    return {
        name
        for photo_id in EXPECTED_IDS
        for name in (f"{photo_id}.webp", f"{photo_id}-thumb.webp")
    }


@pytest.fixture
def built_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    monkeypatch.setattr(build, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(build, "DIST_DIR", tmp_path / "dist")
    monkeypatch.setenv(
        "SITE_BASE_URL",
        "https://divineriverchurch.org",
    )
    assert not (tmp_path / "divine_pics_full").exists()
    assert not (tmp_path / "divine_pics_summary").exists()
    build.build()
    return tmp_path


def test_manifest_and_webp_assets_match_approved_gallery():
    photos = _manifest_photos()
    assert len(photos) == 11
    assert [photo["id"] for photo in photos] == EXPECTED_IDS
    assert [photo["order"] for photo in photos] == list(range(1, 12))
    assert [photo["original_filename"] for photo in photos] == [
        f"{photo_id}.jpg" for photo_id in EXPECTED_IDS
    ]
    assert len({photo["id"] for photo in photos}) == 11
    assert len({photo["original_filename"] for photo in photos}) == 11

    thumb_paths: set[str] = set()
    large_paths: set[str] = set()

    for photo in photos:
        photo_id = photo["id"]
        assert photo["alt"].strip()
        assert photo["caption"].strip()
        text = f"{photo['alt']} {photo['caption']}".lower()
        for term in NEUTRAL_FORBIDDEN_TERMS:
            assert term not in text

        assert photo["placements"] == REQUIRED_PLACEMENTS[photo_id]
        assert photo["thumb"] == (
            f"images/thanksgiving/{photo_id}-thumb.webp"
        )
        assert photo["large"] == (
            f"images/thanksgiving/{photo_id}.webp"
        )
        assert photo["thumb"] not in thumb_paths
        assert photo["large"] not in large_paths
        thumb_paths.add(photo["thumb"])
        large_paths.add(photo["large"])

        for field in (
            "width",
            "height",
            "thumb_width",
            "thumb_height",
        ):
            value = photo[field]
            assert isinstance(value, int) and not isinstance(value, bool)
            assert value > 0

        thumb_file = PROJECT_ROOT / "src" / "assets" / photo["thumb"]
        large_file = PROJECT_ROOT / "src" / "assets" / photo["large"]
        assert thumb_file.is_file()
        assert large_file.is_file()
        assert thumb_file.stat().st_size > 0
        assert large_file.stat().st_size > 0

        assert build._inspect_thanksgiving_webp(
            photo["thumb"],
            f"{photo_id} thumbnail",
        ) == (photo["thumb_width"], photo["thumb_height"])
        assert build._inspect_thanksgiving_webp(
            photo["large"],
            f"{photo_id} large image",
        ) == (photo["width"], photo["height"])

        for path in (thumb_file, large_file):
            data = path.read_bytes()
            assert data[:4] == b"RIFF"
            assert data[8:12] == b"WEBP"
            chunks = _webp_chunks(data)
            assert b"VP8 " in chunks or b"VP8L" in chunks
            assert b"EXIF" not in chunks
            assert b"XMP " not in chunks
            assert b"ANIM" not in chunks
            assert b"ANMF" not in chunks
            if b"VP8X" in chunks:
                offset = data.index(b"VP8X")
                flags = data[offset + 8]
                assert not (flags & 0x08)
                assert not (flags & 0x04)
                assert not (flags & 0x02)

    actual_src_names = {path.name for path in GALLERY_ASSETS.iterdir()}
    assert actual_src_names == _expected_gallery_names()
    assert all(
        path.is_file() and path.suffix.lower() == ".webp"
        for path in GALLERY_ASSETS.iterdir()
    )
    assert not any(
        path.suffix.lower() in {".jpg", ".jpeg", ".zip", ".png"}
        or "master" in path.name.lower()
        for path in GALLERY_ASSETS.rglob("*")
        if path.is_file()
    )


def test_gallery_validation_rejects_bad_manifest_entries():
    original = build.load_all_data()["thanksgiving_gallery"]

    reordered = copy.deepcopy(original)
    reordered["photos"][0], reordered["photos"][1] = (
        reordered["photos"][1],
        reordered["photos"][0],
    )
    with pytest.raises(build.BuildValidationError):
        build.validate_thanksgiving_gallery(reordered)

    missing_photo = copy.deepcopy(original)
    missing_photo["photos"].pop()
    with pytest.raises(build.BuildValidationError):
        build.validate_thanksgiving_gallery(missing_photo)

    blank_alt = copy.deepcopy(original)
    blank_alt["photos"][0]["alt"] = " "
    with pytest.raises(build.BuildValidationError):
        build.validate_thanksgiving_gallery(blank_alt)

    bad_placement = copy.deepcopy(original)
    bad_placement["photos"][0]["placements"] = ["home", "elsewhere"]
    with pytest.raises(build.BuildValidationError):
        build.validate_thanksgiving_gallery(bad_placement)

    wrong_dimensions = copy.deepcopy(original)
    wrong_dimensions["photos"][0]["width"] += 1
    with pytest.raises(build.BuildValidationError):
        build.validate_thanksgiving_gallery(wrong_dimensions)


def test_rendered_gallery_pages_placements_lightbox_and_output_boundaries(
    built_root: Path,
):
    dist = built_root / "dist"
    photos = _manifest_photos()
    by_id = {photo["id"]: photo for photo in photos}
    expected_lightbox = [
        {
            "id": photo["id"],
            "src": build.asset_url(photo["large"]),
            "alt": photo["alt"],
            "caption": photo["caption"],
            "width": photo["width"],
            "height": photo["height"],
        }
        for photo in photos
    ]

    parsed_pages: dict[str, PageParser] = {}
    html_pages: dict[str, str] = {}

    for page_name, relative_path in PAGE_PATHS.items():
        html, parser = _parse_page(dist / relative_path)
        parsed_pages[page_name] = parser
        html_pages[page_name] = html

        for tag, attrs in parser.trigger_tags():
            assert tag == "a"
            assert "sermon" not in attrs.get("class", "")
            assert "event" not in attrs.get("class", "")

        for image in parser.images:
            assert "data-thanksgiving-photo" not in image

        if page_name in {"home", "about", "ministries", "sermons"}:
            assert len(parser.scripts) == 1
            payload = json.loads(
                parser.scripts["thanksgiving-gallery-data"]
            )
            assert payload == expected_lightbox
            assert "thanksgiving-lightbox-data" not in parser.scripts

            dialogs = [
                attrs
                for tag, attrs in parser.tags
                if tag == "dialog"
                and "data-thanksgiving-lightbox" in attrs
            ]
            assert len(dialogs) == 1
            dialog = dialogs[0]
            assert dialog.get("aria-modal") == "true"
            assert dialog.get("aria-labelledby") == (
                "thanksgiving-lightbox-title"
            )
            assert 'id="thanksgiving-lightbox-title"' in html
            assert "Thanksgiving Photography Gallery" in html

            for marker in (
                "data-thanksgiving-lightbox-close",
                "data-thanksgiving-lightbox-image",
                "data-thanksgiving-lightbox-caption",
                "data-thanksgiving-lightbox-prev",
                "data-thanksgiving-lightbox-next",
                "data-thanksgiving-lightbox-position",
            ):
                assert any(
                    marker in attrs for _tag, attrs in parser.tags
                )
            assert re.search(r">\s*1 of 11\s*<", html)
            image_attrs = [
                attrs
                for _tag, attrs in parser.tags
                if "data-thanksgiving-lightbox-image" in attrs
            ][0]
            assert "src" not in image_attrs
        else:
            assert parser.scripts == {}
            assert not parser.thanksgiving_links
            assert not any(
                tag == "dialog"
                and "data-thanksgiving-lightbox" in attrs
                for tag, attrs in parser.tags
            )

    for page_name, expected_ids in {
        "home": EXPECTED_IDS,
        "about": ["1V2A3459"],
        "ministries": ["1V2A3616", "1V2A3554"],
        "sermons": ["1V2A3783"],
    }.items():
        parser = parsed_pages[page_name]
        links = parser.thanksgiving_links
        link_ids = [
            link["attrs"]["data-thanksgiving-photo"]
            for link in links
        ]
        assert len(links) == len(expected_ids)
        assert set(link_ids) == set(expected_ids)
        assert len(link_ids) == len(set(link_ids))
        if page_name == "home":
            assert link_ids[0] == "1V2A3952"

        for link in links:
            photo_id = link["attrs"]["data-thanksgiving-photo"]
            photo = by_id[photo_id]
            anchor = link["attrs"]
            assert anchor["href"] == build.asset_url(photo["large"])
            assert "?v=" in anchor["href"]
            assert len(link["images"]) == 1
            image = link["images"][0]
            assert image["src"] == build.asset_url(photo["thumb"])
            assert "?v=" in image["src"]
            assert image["alt"] == photo["alt"]
            assert image["width"] == str(photo["thumb_width"])
            assert image["height"] == str(photo["thumb_height"])
            assert image["loading"] == "lazy"
            assert image["decoding"] == "async"

    assert parsed_pages["events"].trigger_tags() == []

    home_html = html_pages["home"]
    vision_position = home_html.index("Our Vision")
    mission_position = home_html.index("Our Mission")
    gallery_heading_position = home_html.index(
        "Life at Divine River Church"
    )
    mission_end = home_html.index("</section>", mission_position)
    gallery_section_marker = home_html.index(
        'class="section home-section thanksgiving-home-section"'
    )
    gallery_section_start = home_html.rfind(
        "<section",
        0,
        gallery_section_marker,
    )
    between = home_html[
        mission_end + len("</section>"):gallery_section_start
    ]
    assert "<section" not in between
    worship_after_position = home_html.index(
        "Worship With Us",
        gallery_heading_position,
    )
    coming_up_position = home_html.index(
        "data-coming-up-next",
        worship_after_position,
    )
    assert (
        vision_position
        < mission_position
        < mission_end
        < gallery_section_start
        < gallery_heading_position
        < worship_after_position
        < coming_up_position
    )
    assert "home-hero-card" in home_html
    assert "Plan Your Visit" in home_html
    assert "Get Directions" in home_html
    assert "data-coming-up-next" in home_html
    assert 'id="coming-up-next-data"' in home_html

    for page_name, relative_path in PAGE_PATHS.items():
        page_bytes = (dist / relative_path).read_bytes()
        assert page_bytes
        assert b"divine_pics_full" not in page_bytes
        assert b"divine_pics_summary" not in page_bytes

    for path in dist.rglob("*"):
        if not path.is_file():
            continue
        assert path.suffix.lower() != ".zip"
        assert "divine_pics_full" not in path.parts
        assert "divine_pics_summary" not in path.parts
        if path.suffix.lower() in {
            ".html",
            ".css",
            ".js",
            ".xml",
            ".txt",
            ".json",
        }:
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert "divine_pics_full" not in text
            assert "divine_pics_summary" not in text
            assert not re.search(
                r"divine_pics_(?:full|summary).*\.(?:zip|jpg|jpeg)",
                text,
                re.IGNORECASE,
            )

    dist_gallery = dist / "assets" / "images" / "thanksgiving"
    assert dist_gallery.is_dir()
    assert {path.name for path in dist_gallery.iterdir()} == (
        _expected_gallery_names()
    )
    assert all(
        path.is_file() and path.suffix.lower() == ".webp"
        for path in dist_gallery.iterdir()
    )

    existing_jpegs = [
        path
        for path in (PROJECT_ROOT / "src" / "assets").rglob("*")
        if path.is_file()
        and path.suffix.lower() in {".jpg", ".jpeg"}
        and "thanksgiving" not in path.parts
    ]
    assert existing_jpegs
    assert any(
        path.name == "divine-river-church-logo_1.jpg"
        for path in existing_jpegs
    )
    assert any("sermons" in path.parts for path in existing_jpegs)
    for source_path in existing_jpegs:
        relative = source_path.relative_to(
            PROJECT_ROOT / "src" / "assets"
        )
        output_path = dist / "assets" / relative
        assert output_path.is_file()
        assert output_path.read_bytes() == source_path.read_bytes()
