from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Mapping

DEFAULT_OPERATION = "submit_draft"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PAYLOAD_FIELDS = (
    "event_id",
    "title",
    "change_type",
    "details",
    "video_links",
    "media_requests",
)


def normalize_actor_identity(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip().casefold()


def normalize_operation(value: Any, default: str = DEFAULT_OPERATION) -> str:
    parsed = str(value or "").strip().casefold()
    return parsed or default


def normalize_request_id(value: Any) -> str | None:
    if value is None:
        return None
    parsed = str(value).strip()
    return parsed or None


def normalized_idempotency_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    event_id = payload.get("event_id")
    title = payload.get("title")
    change_type = payload.get("change_type")
    details = payload.get("details")
    video_links = payload.get("video_links")
    media_requests = payload.get("media_requests")
    return {
        "event_id": event_id.strip() if isinstance(event_id, str) else event_id,
        "title": title.strip() if isinstance(title, str) else title,
        "change_type": (
            str(change_type).strip().lower()
            if isinstance(change_type, str) and change_type.strip()
            else "content"
        ),
        "details": details if isinstance(details, dict) else {},
        "video_links": list(video_links) if isinstance(video_links, list) else [],
        "media_requests": (
            list(media_requests) if isinstance(media_requests, list) else []
        ),
    }


def idempotency_payload_hash(payload: Mapping[str, Any]) -> str:
    normalized = normalized_idempotency_payload(payload)
    encoded = json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def valid_payload_hash(value: Any) -> str | None:
    if isinstance(value, str):
        candidate = value.strip().lower()
        if _SHA256_RE.fullmatch(candidate):
            return candidate
    return None


__all__ = [
    "DEFAULT_OPERATION",
    "idempotency_payload_hash",
    "normalize_actor_identity",
    "normalize_operation",
    "normalize_request_id",
    "normalized_idempotency_payload",
    "valid_payload_hash",
]
