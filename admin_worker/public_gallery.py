from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Mapping

from .gallery_media import GalleryValidationError, compute_manifest_sha256, normalize_relative_path


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_public_gallery_update(
    events_payload: Mapping[str, Any],
    event_id: str,
    manifest: Mapping[str, Any],
    file_reader: Callable[[str], bytes],
    *,
    request_id: str,
    source_commit_sha: str,
    approved_poster_replacement: bool = False,
) -> dict[str, Any]:
    """Build the exact public files for an approved gallery handoff."""
    payload = copy.deepcopy(dict(events_payload))
    events = payload.get("events")
    if not isinstance(events, list):
        raise GalleryValidationError("events.json must contain an events list.")
    event = next((item for item in events if item.get("id") == event_id), None)
    if event is None:
        raise GalleryValidationError(f"Event '{event_id}' was not found.")

    media = event.setdefault("media", {})
    current_poster = media.get("poster")
    manifest_poster = manifest.get("poster")
    if manifest_poster and manifest_poster != current_poster and not approved_poster_replacement:
        raise GalleryValidationError("The active poster changed without explicit approval.")

    public_files: dict[str, bytes] = {}
    public_hashes: dict[str, str] = {}
    gallery_rows = []
    for item in manifest.get("gallery", []):
        if not isinstance(item, dict):
            raise GalleryValidationError("Gallery manifest items must be objects.")
        relative = normalize_relative_path(item.get("image"))
        filename = Path(relative).name
        public_path = f"src/assets/images/events/{event_id}/{filename}"
        data = file_reader(relative)
        if _sha256(data) != item.get("sha256"):
            raise GalleryValidationError(f"Staged image hash mismatch: {relative}")
        public_files[public_path] = data
        public_hashes[public_path] = _sha256(data)
        gallery_rows.append(
            {
                "image": f"assets/images/events/{event_id}/{filename}",
                "alt": item.get("alt"),
                "layout": item.get("layout") or "portrait",
            }
        )

    if approved_poster_replacement and manifest_poster:
        poster_data = file_reader(manifest_poster)
        poster_filename = Path(manifest_poster).name
        poster_public = f"src/assets/images/events/{event_id}/{poster_filename}"
        public_files[poster_public] = poster_data
        public_hashes[poster_public] = _sha256(poster_data)
        media["poster"] = f"assets/images/events/{event_id}/{poster_filename}"

    media["gallery"] = gallery_rows
    return {
        "request_id": request_id,
        "event_id": event_id,
        "manifest_sha256": compute_manifest_sha256(manifest),
        "source_commit_sha": source_commit_sha,
        "events": payload,
        "files": public_files,
        "file_sha256": public_hashes,
    }
