"""Prepare the 11 approved Thanksgiving WebP photos and gallery manifest.

This helper is run locally by an editor when the approved source photos are
available in ``divine_pics_full/``. The production build and CI never read that
folder and do not require Pillow.
"""

from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = PROJECT_ROOT / "divine_pics_full"
OUTPUT_DIR = PROJECT_ROOT / "src" / "assets" / "images" / "thanksgiving"
MANIFEST_PATH = PROJECT_ROOT / "src" / "data" / "thanksgiving_gallery.json"

THUMB_LONG_EDGE = 1080
LARGE_LONG_EDGE = 1920
THUMB_MIN_BYTES = 100 * 1024
THUMB_MAX_BYTES = 250 * 1024
LARGE_MAX_BYTES = 450 * 1024

PHOTOS: list[dict[str, Any]] = [
    {
        "id": "1V2A3952",
        "alt": (
            "Choir singing at Divine River Church with blue and white "
            "floral decorations"
        ),
        "caption": "A choir gathered in worship.",
        "placements": ["home"],
    },
    {
        "id": "1V2A3459",
        "alt": "A speaker addressing the congregation inside the church",
        "caption": "Sharing a message with the congregation.",
        "placements": ["home", "about"],
    },
    {
        "id": "1V2A3912",
        "alt": "A group gathered at the front of the church during a service",
        "caption": "Gathered together at the front of the church.",
        "placements": ["home"],
    },
    {
        "id": "1V2A3416",
        "alt": "A woman singing into a microphone during a church gathering",
        "caption": "Lifting a song in worship.",
        "placements": ["home"],
    },
    {
        "id": "1V2A3539",
        "alt": "A smiling church attendee during a gathering",
        "caption": "A joyful moment of fellowship.",
        "placements": ["home"],
    },
    {
        "id": "1V2A3654",
        "alt": "Two worshippers standing together during a church gathering",
        "caption": "Worshipping together.",
        "placements": ["home"],
    },
    {
        "id": "1V2A3616",
        "alt": "A drummer playing during a church gathering",
        "caption": "Keeping rhythm during worship.",
        "placements": ["home", "ministries"],
    },
    {
        "id": "1V2A3554",
        "alt": "A camera operator filming during a church gathering",
        "caption": "Capturing the gathering on camera.",
        "placements": ["home", "ministries"],
    },
    {
        "id": "1V2A3783",
        "alt": "A speaker at a lectern addressing the congregation",
        "caption": "Speaking from the lectern.",
        "placements": ["home", "sermons"],
    },
    {
        "id": "1V2A3991",
        "alt": "A smiling woman in choir attire at a church gathering",
        "caption": "Joy shared in choir.",
        "placements": ["home"],
    },
    {
        "id": "1V2A4088",
        "alt": "Two people posing together at a church gathering",
        "caption": "Posing together at a church gathering.",
        "placements": ["home"],
    },
]


def resize_to_long_edge(image: Image.Image, long_edge: int) -> Image.Image:
    width, height = image.size
    current_long_edge = max(width, height)
    if current_long_edge <= long_edge:
        return image.copy()
    scale = long_edge / current_long_edge
    size = (
        max(1, round(width * scale)),
        max(1, round(height * scale)),
    )
    return image.resize(size, Image.Resampling.LANCZOS)


def clean_rgb(image: Image.Image) -> Image.Image:
    oriented = ImageOps.exif_transpose(image).convert("RGB")
    clean = Image.new("RGB", oriented.size)
    clean.paste(oriented)
    return clean


def encode_webp(
    image: Image.Image,
    *,
    target: int,
    maximum: int,
    minimum: int,
    maximum_quality: int = 92,
) -> bytes:
    best: bytes | None = None
    for quality in range(maximum_quality, minimum - 1, -1):
        buffer = BytesIO()
        image.save(
            buffer,
            format="WEBP",
            quality=quality,
            method=6,
        )
        data = buffer.getvalue()
        if len(data) <= maximum:
            if best is None or abs(len(data) - target) < abs(len(best) - target):
                best = data
            if len(data) <= target:
                break
    if best is None:
        raise RuntimeError(f"Could not encode WebP below {maximum} bytes")
    return best


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest_photos: list[dict[str, Any]] = []

    for order, entry in enumerate(PHOTOS, start=1):
        photo_id = entry["id"]
        original_name = f"{photo_id}.jpg"
        source_path = SOURCE_DIR / original_name
        if not source_path.is_file():
            raise FileNotFoundError(f"Missing approved photo: {source_path}")

        with Image.open(source_path) as source:
            source.load()
            if source.format != "JPEG":
                raise ValueError(f"{source_path.name} is not a JPEG")
            if source.mode not in ("RGB", "L"):
                raise ValueError(f"{source_path.name} is not RGB")
            clean = clean_rgb(source)

        large = resize_to_long_edge(clean, LARGE_LONG_EDGE)
        thumb = resize_to_long_edge(clean, THUMB_LONG_EDGE)

        large_bytes = encode_webp(
            large,
            target=240 * 1024,
            maximum=LARGE_MAX_BYTES,
            minimum=65,
        )
        thumb_bytes = encode_webp(
            thumb,
            target=200 * 1024,
            maximum=THUMB_MAX_BYTES,
            minimum=60,
            maximum_quality=100,
        )

        large_path = OUTPUT_DIR / f"{photo_id}.webp"
        thumb_path = OUTPUT_DIR / f"{photo_id}-thumb.webp"
        large_path.write_bytes(large_bytes)
        thumb_path.write_bytes(thumb_bytes)

        for path in (large_path, thumb_path):
            with Image.open(path) as check:
                check.load()
                if check.format != "WEBP":
                    raise ValueError(f"{path.name} did not encode as WebP")
                if check.getexif():
                    raise ValueError(f"{path.name} retained EXIF metadata")
                if getattr(check, "getxmp", lambda: None)():
                    raise ValueError(f"{path.name} retained XMP metadata")

        manifest_photos.append(
            {
                "id": photo_id,
                "original_filename": original_name,
                "order": order,
                "thumb": f"images/thanksgiving/{thumb_path.name}",
                "large": f"images/thanksgiving/{large_path.name}",
                "width": large.width,
                "height": large.height,
                "thumb_width": thumb.width,
                "thumb_height": thumb.height,
                "alt": entry["alt"],
                "caption": entry["caption"],
                "placements": entry["placements"],
            }
        )

        print(
            f"{original_name} -> {thumb_path.name} "
            f"({thumb_path.stat().st_size / 1024:.1f} KB, "
            f"{thumb.width}x{thumb.height}); {large_path.name} "
            f"({large_path.stat().st_size / 1024:.1f} KB, "
            f"{large.width}x{large.height})"
        )

    MANIFEST_PATH.write_text(
        json.dumps({"photos": manifest_photos}, indent=2, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {MANIFEST_PATH.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
