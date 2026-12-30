from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import re
import shutil
import struct
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Mapping

from .audit import AuditEntry, AuditLog, utc_timestamp

ALLOWED_MIME = frozenset({"image/jpeg", "image/png", "image/webp"})
EXTENSION_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
ALLOWED_LAYOUTS = frozenset({"portrait", "wide", "square"})
EVENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,79}$")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
DEFAULT_MAX_FILE_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_TOTAL_BYTES = 50 * 1024 * 1024
DEFAULT_MAX_DIMENSION = 12000
DEFAULT_CLEANUP_DAYS = 90


class GalleryError(Exception):
    status = 400
    code = "gallery_error"

    def __init__(self, message: str, *, status: int | None = None, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if status is not None:
            self.status = status
        if code is not None:
            self.code = code


class GalleryDisabledError(GalleryError):
    status = 503
    code = "gallery_disabled"


class CleanupDisabledError(GalleryError):
    status = 503
    code = "cleanup_disabled"


class GalleryNotFoundError(GalleryError):
    status = 404
    code = "gallery_not_found"


class GalleryForbiddenError(GalleryError):
    status = 403
    code = "forbidden"


class GalleryValidationError(GalleryError):
    status = 422
    code = "gallery_validation_failed"


class BackupVerificationError(GalleryError):
    status = 409
    code = "gallery_backup_failed"


class RevisionConflictError(GalleryError):
    status = 409
    code = "revision_conflict"


class RetentionError(GalleryError):
    status = 409
    code = "retention_not_met"


class CleanupBlockedError(GalleryError):
    status = 409
    code = "cleanup_blocked"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def compute_manifest_sha256(manifest: Mapping[str, Any]) -> str:
    payload = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    return _sha256(_canonical_bytes(payload))


def normalize_relative_path(value: Any, field_name: str = "path") -> str:
    if not isinstance(value, str) or not value.strip():
        raise GalleryValidationError(f"{field_name} is required.")
    raw = value.strip()
    if len(raw) > 300:
        raise GalleryValidationError(f"{field_name} is too long.")
    if "\x00" in raw or "\\" in raw or raw.startswith("/") or ":" in raw:
        raise GalleryValidationError(f"{field_name} must be a safe relative path.")
    parts = raw.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise GalleryValidationError(f"{field_name} must not contain path traversal.")
    if PurePosixPath(raw).is_absolute():
        raise GalleryValidationError(f"{field_name} must be relative.")
    return raw


def _validate_identifier(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise GalleryValidationError(f"{field_name} is invalid.")
    return value


def _validate_event_id(value: Any) -> str:
    if not isinstance(value, str) or not EVENT_ID_RE.fullmatch(value):
        raise GalleryValidationError("event_id is invalid.")
    return value


def _read_u24_le(data: bytes) -> int:
    return data[0] | (data[1] << 8) | (data[2] << 16)


def detect_image(data: bytes) -> tuple[str, int, int]:
    if len(data) >= 24 and data.startswith(b"\x89PNG\r\n\x1a\n"):
        if data[8:12] != b"\x00\x00\x00\r" or data[12:16] != b"IHDR":
            raise GalleryValidationError("PNG header is invalid.")
        width, height = struct.unpack(">II", data[16:24])
        if width <= 0 or height <= 0:
            raise GalleryValidationError("PNG dimensions are invalid.")
        return "image/png", width, height

    if len(data) >= 4 and data.startswith(b"\xff\xd8\xff"):
        index = 2
        sof_markers = {
            0xC0,
            0xC1,
            0xC2,
            0xC3,
            0xC5,
            0xC6,
            0xC7,
            0xC9,
            0xCA,
            0xCB,
            0xCD,
            0xCE,
            0xCF,
        }
        while index < len(data):
            if data[index] != 0xFF:
                raise GalleryValidationError("JPEG structure is invalid.")
            while index < len(data) and data[index] == 0xFF:
                index += 1
            if index >= len(data):
                break
            marker = data[index]
            index += 1
            if marker in {0xD8, 0xD9} or 0xD0 <= marker <= 0xD7:
                continue
            if marker == 0xDA:
                break
            if index + 2 > len(data):
                raise GalleryValidationError("JPEG segment is truncated.")
            length = int.from_bytes(data[index : index + 2], "big")
            if length < 2 or index + length > len(data):
                raise GalleryValidationError("JPEG segment is invalid.")
            if marker in sof_markers:
                if length < 7:
                    raise GalleryValidationError("JPEG dimensions are invalid.")
                height = int.from_bytes(data[index + 3 : index + 5], "big")
                width = int.from_bytes(data[index + 5 : index + 7], "big")
                if width <= 0 or height <= 0:
                    raise GalleryValidationError("JPEG dimensions are invalid.")
                return "image/jpeg", width, height
            index += length
        raise GalleryValidationError("JPEG dimensions are missing.")

    if len(data) >= 30 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk = data[12:16]
        if chunk == b"VP8X":
            if len(data) < 30:
                raise GalleryValidationError("WebP header is truncated.")
            width = _read_u24_le(data[24:27]) + 1
            height = _read_u24_le(data[27:30]) + 1
            return "image/webp", width, height
        if chunk == b"VP8 ":
            if len(data) < 30 or data[23:26] != b"\x9d\x01\x2a":
                raise GalleryValidationError("WebP structure is invalid.")
            width = int.from_bytes(data[26:28], "little") & 0x3FFF
            height = int.from_bytes(data[28:30], "little") & 0x3FFF
            if width <= 0 or height <= 0:
                raise GalleryValidationError("WebP dimensions are invalid.")
            return "image/webp", width, height
        if chunk == b"VP8L":
            if len(data) < 25 or data[20] != 0x2F:
                raise GalleryValidationError("WebP structure is invalid.")
            bits = int.from_bytes(data[21:25], "little")
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
            return "image/webp", width, height
        raise GalleryValidationError("WebP chunk is not supported.")

    raise GalleryValidationError("Only JPEG, PNG, and WebP images are allowed.")


def _validate_alt(value: Any, field_name: str = "alt") -> str:
    if not isinstance(value, str) or not value.strip():
        raise GalleryValidationError(f"{field_name} is required.")
    text = value.strip()
    if len(text) > 500:
        raise GalleryValidationError(f"{field_name} is too long.")
    return text


def _validate_layout(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or value.strip().lower() not in ALLOWED_LAYOUTS:
        raise GalleryValidationError("layout is invalid.")
    return value.strip().lower()


def validate_image(
    path_value: Any,
    data: Any,
    *,
    alt_value: Any,
    layout_value: Any = None,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_dimension: int = DEFAULT_MAX_DIMENSION,
) -> dict[str, Any]:
    path = normalize_relative_path(path_value)
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise GalleryValidationError("Image data is required.")
    payload = bytes(data)
    if len(payload) > max_file_bytes:
        raise GalleryValidationError("Image file exceeds the size limit.")
    extension = PurePosixPath(path).suffix.lower()
    expected_mime = EXTENSION_MIME.get(extension)
    if not expected_mime:
        raise GalleryValidationError("Image file extension is not allowed.")
    mime, width, height = detect_image(payload)
    if mime not in ALLOWED_MIME:
        raise GalleryValidationError("Image MIME type is not allowed.")
    if mime != expected_mime:
        raise GalleryValidationError("Image MIME type does not match its extension.")
    if width <= 0 or height <= 0 or width > max_dimension or height > max_dimension:
        raise GalleryValidationError("Image dimensions are outside the allowed range.")
    item: dict[str, Any] = {
        "image": path,
        "alt": _validate_alt(alt_value),
        "mime": mime,
        "width": width,
        "height": height,
        "size": len(payload),
        "sha256": _sha256(payload),
    }
    layout = _validate_layout(layout_value)
    if layout:
        item["layout"] = layout
    return item


def manifest_file_hashes(manifest: Mapping[str, Any]) -> dict[str, str]:
    files: dict[str, str] = {}
    poster = manifest.get("poster")
    if isinstance(poster, str) and poster:
        poster_sha = manifest.get("poster_sha256")
        if not isinstance(poster_sha, str) or not poster_sha:
            raise GalleryValidationError("Poster hash is missing from the gallery manifest.")
        files[poster] = poster_sha
    gallery = manifest.get("gallery")
    if not isinstance(gallery, list):
        raise GalleryValidationError("Gallery manifest is invalid.")
    for item in gallery:
        if not isinstance(item, Mapping):
            raise GalleryValidationError("Gallery manifest item is invalid.")
        path = item.get("image")
        digest = item.get("sha256")
        if not isinstance(path, str) or not isinstance(digest, str):
            raise GalleryValidationError("Gallery manifest image metadata is invalid.")
        if path in files:
            raise GalleryValidationError("Gallery manifest contains duplicate paths.")
        files[path] = digest
    return files


def _validate_file_metadata(manifest: Mapping[str, Any], files: Mapping[str, bytes]) -> None:
    expected = manifest_file_hashes(manifest)
    if set(expected) != set(files):
        raise GalleryValidationError("Gallery file set does not match the manifest.")
    for path, digest in expected.items():
        if _sha256(files[path]) != digest:
            raise GalleryValidationError(f"Gallery file hash mismatch: {path}")


class LocalGalleryStorage:
    def __init__(self, root: str | Path, *, private_backups_enabled: bool = True) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.private_backups_enabled = bool(private_backups_enabled)

    @property
    def is_private_backup_configured(self) -> bool:
        return self.private_backups_enabled

    def _safe_path(self, relative: str) -> Path:
        safe = normalize_relative_path(relative)
        path = (self.root / safe).resolve()
        if self.root not in path.parents and path != self.root:
            raise GalleryValidationError("Storage path escaped the configured root.")
        return path

    def _atomic_write_bytes(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
        try:
            with temp.open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, path)
        finally:
            if temp.exists():
                temp.unlink()

    def _atomic_write_json(self, path: Path, payload: Mapping[str, Any]) -> None:
        self._atomic_write_bytes(path, _canonical_bytes(payload) + b"\n")

    def _event_dir(self, event_id: str) -> Path:
        _validate_event_id(event_id)
        return self._safe_path(f"events/{event_id}")

    def _version_dir(self, event_id: str, version_id: str) -> Path:
        _validate_identifier(version_id, "version_id")
        return self._event_dir(event_id) / "versions" / version_id

    def _backup_dir(self, event_id: str, backup_id: str) -> Path:
        _validate_event_id(event_id)
        _validate_identifier(backup_id, "backup_id")
        return self._safe_path(f"private/backups/{event_id}/{backup_id}")

    def _staging_dir(self, request_id: str) -> Path:
        _validate_identifier(request_id, "request_id")
        return self._safe_path(f"staging/{request_id}")

    def _request_path(self, event_id: str, request_id: str) -> Path:
        _validate_identifier(request_id, "request_id")
        return self._event_dir(event_id) / "requests" / f"{request_id}.json"

    def _cleanup_path(self, request_id: str) -> Path:
        _validate_identifier(request_id, "request_id")
        return self._safe_path(f"cleanups/{request_id}.json")

    def _write_tree_atomic(self, target: Path, files: Mapping[str, bytes], metadata: Mapping[str, Any]) -> None:
        if target.exists():
            raise GalleryError("The target storage version already exists.", status=409, code="storage_conflict")
        parent = target.parent
        parent.mkdir(parents=True, exist_ok=True)
        temp = parent / f".{target.name}.{uuid.uuid4().hex}.tmp"
        try:
            temp.mkdir(parents=True)
            for relative, data in files.items():
                safe = normalize_relative_path(relative)
                destination = temp / "files" / safe
                destination.parent.mkdir(parents=True, exist_ok=True)
                with destination.open("wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
            self._atomic_write_json(temp / "manifest.json", metadata.get("manifest", {}))
            if "backup" in metadata:
                self._atomic_write_json(temp / "backup.json", metadata["backup"])
            os.replace(temp, target)
        except Exception:
            if temp.exists():
                shutil.rmtree(temp, ignore_errors=True)
            raise

    def load_state(self, event_id: str) -> dict[str, Any]:
        path = self._event_dir(event_id) / "state.json"
        if not path.exists():
            raise GalleryNotFoundError("Gallery event was not found.")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise GalleryError("Gallery state is unreadable.", status=500, code="gallery_state_unreadable") from exc

    def save_state(self, event_id: str, state: Mapping[str, Any]) -> None:
        self._atomic_write_json(self._event_dir(event_id) / "state.json", state)

    def initialize_event(
        self,
        event_id: str,
        manifest: Mapping[str, Any],
        files: Mapping[str, bytes],
        *,
        version_id: str = "v1",
        created_at: str,
        source_revision: str,
    ) -> dict[str, Any]:
        event_dir = self._event_dir(event_id)
        if (event_dir / "state.json").exists():
            raise GalleryError("Gallery event already exists.", status=409, code="gallery_exists")
        manifest_sha = compute_manifest_sha256(manifest)
        self._write_tree_atomic(
            self._version_dir(event_id, version_id),
            files,
            {"manifest": dict(manifest)},
        )
        state = {
            "event_id": event_id,
            "active_version": version_id,
            "rollback_version": None,
            "next_version": 2,
            "versions": {
                version_id: {
                    "manifest_sha256": manifest_sha,
                    "created_at": created_at,
                    "source_revision": source_revision,
                    "files": manifest_file_hashes(manifest),
                }
            },
            "backups": {},
        }
        self.save_state(event_id, state)
        return state

    def load_manifest(self, event_id: str, version_id: str) -> dict[str, Any]:
        path = self._version_dir(event_id, version_id) / "manifest.json"
        if not path.exists():
            raise GalleryNotFoundError("Gallery manifest version was not found.")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise GalleryError("Gallery manifest is unreadable.", status=500, code="gallery_manifest_unreadable") from exc

    def read_version_file(self, event_id: str, version_id: str, relative: str) -> bytes:
        safe = normalize_relative_path(relative)
        path = self._version_dir(event_id, version_id) / "files" / safe
        try:
            return path.read_bytes()
        except OSError as exc:
            raise BackupVerificationError(f"Gallery file is unreadable: {safe}") from exc

    def write_version(
        self,
        event_id: str,
        version_id: str,
        manifest: Mapping[str, Any],
        files: Mapping[str, bytes],
    ) -> None:
        self._write_tree_atomic(
            self._version_dir(event_id, version_id),
            files,
            {"manifest": dict(manifest)},
        )

    def delete_version(self, event_id: str, version_id: str) -> None:
        target = self._version_dir(event_id, version_id)
        if target.exists():
            shutil.rmtree(target)

    def write_backup(
        self,
        event_id: str,
        backup_id: str,
        version_id: str,
        manifest: Mapping[str, Any],
        files: Mapping[str, bytes],
        *,
        created_at: str,
    ) -> dict[str, Any]:
        meta = {
            "id": backup_id,
            "event_id": event_id,
            "version_id": version_id,
            "created_at": created_at,
            "manifest_sha256": compute_manifest_sha256(manifest),
            "files": {
                path: {"sha256": _sha256(data), "size": len(data)}
                for path, data in sorted(files.items())
            },
        }
        self._write_tree_atomic(
            self._backup_dir(event_id, backup_id),
            files,
            {"manifest": dict(manifest), "backup": meta},
        )
        return meta

    def load_backup(self, event_id: str, backup_id: str) -> dict[str, Any]:
        path = self._backup_dir(event_id, backup_id) / "backup.json"
        if not path.exists():
            raise GalleryNotFoundError("Gallery backup was not found.")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise GalleryError("Gallery backup metadata is unreadable.", status=500, code="backup_unreadable") from exc

    def read_backup_file(self, event_id: str, backup_id: str, relative: str) -> bytes:
        safe = normalize_relative_path(relative)
        path = self._backup_dir(event_id, backup_id) / "files" / safe
        try:
            return path.read_bytes()
        except OSError as exc:
            raise BackupVerificationError(f"Backup file is unreadable: {safe}") from exc

    def delete_backup(self, event_id: str, backup_id: str) -> None:
        target = self._backup_dir(event_id, backup_id)
        if target.exists():
            shutil.rmtree(target)

    def backup_exists(self, event_id: str, backup_id: str) -> bool:
        return self._backup_dir(event_id, backup_id).is_dir()

    def write_staging(self, request_id: str, files: Mapping[str, bytes]) -> None:
        target = self._staging_dir(request_id)
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        try:
            for relative, data in files.items():
                safe = normalize_relative_path(relative)
                destination = target / "files" / safe
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
        except Exception:
            shutil.rmtree(target, ignore_errors=True)
            raise

    def read_staging_file(self, request_id: str, relative: str) -> bytes:
        safe = normalize_relative_path(relative)
        path = self._staging_dir(request_id) / "files" / safe
        try:
            return path.read_bytes()
        except OSError as exc:
            raise GalleryValidationError(f"Staged file is unreadable: {safe}") from exc

    def delete_staging(self, request_id: str) -> None:
        target = self._staging_dir(request_id)
        if target.exists():
            shutil.rmtree(target)

    def save_request(self, event_id: str, request: Mapping[str, Any]) -> None:
        self._atomic_write_json(self._request_path(event_id, str(request["id"])), request)

    def find_request_event(self, request_id: str) -> str | None:
        _validate_identifier(request_id, "request_id")
        events_dir = self.root / "events"
        if not events_dir.exists():
            return None
        for event_dir in sorted(events_dir.iterdir()):
            if not event_dir.is_dir():
                continue
            if (event_dir / "requests" / f"{request_id}.json").exists():
                return event_dir.name
        return None

    def load_request(self, event_id: str, request_id: str) -> dict[str, Any]:
        path = self._request_path(event_id, request_id)
        if not path.exists():
            raise GalleryNotFoundError("Gallery replacement request was not found.")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise GalleryError("Gallery replacement request is unreadable.", status=500) from exc

    def save_cleanup(self, request: Mapping[str, Any]) -> None:
        self._atomic_write_json(self._cleanup_path(str(request["id"])), request)

    def load_cleanup(self, request_id: str) -> dict[str, Any]:
        path = self._cleanup_path(request_id)
        if not path.exists():
            raise GalleryNotFoundError("Gallery cleanup request was not found.")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise GalleryError("Gallery cleanup request is unreadable.", status=500) from exc

    def list_event_ids(self) -> list[str]:
        events_dir = self.root / "events"
        if not events_dir.exists():
            return []
        return sorted(
            path.name
            for path in events_dir.iterdir()
            if path.is_dir() and (path / "state.json").exists()
        )

    def backup_file_path(self, event_id: str, backup_id: str, relative: str) -> Path:
        safe = normalize_relative_path(relative)
        return self._backup_dir(event_id, backup_id) / "files" / safe


class GalleryService:
    def __init__(
        self,
        storage: LocalGalleryStorage,
        *,
        audit: AuditLog | None = None,
        clock: Callable[[], datetime] | None = None,
        cleanup_days: int = DEFAULT_CLEANUP_DAYS,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
        max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
        max_dimension: int = DEFAULT_MAX_DIMENSION,
    ) -> None:
        self.storage = storage
        self.audit = audit
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.cleanup_days = max(DEFAULT_CLEANUP_DAYS, int(cleanup_days))
        self.max_file_bytes = int(max_file_bytes)
        self.max_total_bytes = int(max_total_bytes)
        self.max_dimension = int(max_dimension)
        self._locks: dict[str, threading.RLock] = {}
        self._locks_guard = threading.Lock()

    def _lock_for(self, event_id: str) -> threading.RLock:
        with self._locks_guard:
            lock = self._locks.get(event_id)
            if lock is None:
                lock = threading.RLock()
                self._locks[event_id] = lock
            return lock

    def _now(self) -> datetime:
        value = self.clock()
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def _timestamp(self) -> str:
        return utc_timestamp(self.clock)

    def _record(
        self,
        actor: str,
        role: str,
        source_revision: str,
        action: str,
        target: str,
        metadata: Mapping[str, Any],
    ) -> AuditEntry | None:
        if self.audit is None:
            return None
        return self.audit.append(
            actor=actor,
            role=role,
            source_revision=source_revision,
            action=action,
            target=target,
            commit_sha=None,
            metadata=metadata,
        )

    def _require_storage(self) -> None:
        if not self.storage.is_private_backup_configured:
            raise GalleryDisabledError("Private gallery backup storage is not configured.")

    def _require_cleanup_storage(self) -> None:
        if not self.storage.is_private_backup_configured:
            raise CleanupDisabledError("Destructive cleanup is disabled because private backup storage is not configured.")

    def _active(self, event_id: str) -> tuple[dict[str, Any], dict[str, Any], str]:
        state = self.storage.load_state(event_id)
        version_id = state.get("active_version")
        if not isinstance(version_id, str) or not version_id:
            raise GalleryError("Gallery active version pointer is missing.", status=500)
        manifest = self.storage.load_manifest(event_id, version_id)
        manifest_sha = compute_manifest_sha256(manifest)
        expected_sha = state.get("versions", {}).get(version_id, {}).get("manifest_sha256")
        if expected_sha != manifest_sha:
            raise GalleryError("Gallery active manifest hash mismatch.", status=500, code="manifest_hash_mismatch")
        return state, manifest, manifest_sha

    def _read_version_files(self, event_id: str, version_id: str, manifest: Mapping[str, Any]) -> dict[str, bytes]:
        files: dict[str, bytes] = {}
        for path, digest in manifest_file_hashes(manifest).items():
            data = self.storage.read_version_file(event_id, version_id, path)
            if _sha256(data) != digest:
                raise BackupVerificationError(f"Active gallery file hash mismatch: {path}")
            files[path] = data
        return files

    def _verify_backup(self, event_id: str, backup_id: str) -> dict[str, Any]:
        meta = self.storage.load_backup(event_id, backup_id)
        files = meta.get("files")
        if not isinstance(files, dict) or not files:
            raise BackupVerificationError("Gallery backup metadata is invalid.")
        state = self.storage.load_state(event_id)
        version_id = meta.get("version_id")
        version_meta = state.get("versions", {}).get(version_id)
        if not isinstance(version_meta, dict):
            raise BackupVerificationError("Gallery backup version metadata is missing.")
        if meta.get("manifest_sha256") != version_meta.get("manifest_sha256"):
            raise BackupVerificationError("Gallery backup manifest hash does not match the stored version.")
        expected_files = version_meta.get("files")
        if not isinstance(expected_files, dict) or set(files) != set(expected_files):
            raise BackupVerificationError("Gallery backup file set does not match the stored version.")
        for path, info in files.items():
            if not isinstance(info, dict):
                raise BackupVerificationError("Gallery backup file metadata is invalid.")
            if info.get("sha256") != expected_files.get(path):
                raise BackupVerificationError(f"Gallery backup metadata hash mismatch: {path}")
            try:
                data = self.storage.read_backup_file(event_id, backup_id, path)
            except OSError as exc:
                raise BackupVerificationError(f"Gallery backup is unreadable: {path}") from exc
            if _sha256(data) != info.get("sha256") or len(data) != info.get("size"):
                raise BackupVerificationError(f"Gallery backup verification failed: {path}")
        return meta

    def _cleanup_staging(self, request_id: str) -> None:
        self.storage.delete_staging(request_id)

    def initialize_event(
        self,
        event_id: str,
        *,
        poster_path: str,
        poster_alt: str,
        poster_data: bytes,
        gallery: list[dict[str, Any]],
        source_revision: str,
    ) -> dict[str, Any]:
        event_id = _validate_event_id(event_id)
        poster_item = validate_image(
            poster_path,
            poster_data,
            alt_value=poster_alt,
            max_file_bytes=self.max_file_bytes,
            max_dimension=self.max_dimension,
        )
        files: dict[str, bytes] = {poster_item["image"]: bytes(poster_data)}
        gallery_items: list[dict[str, Any]] = []
        seen = {poster_item["image"]}
        total = len(poster_data)
        if not isinstance(gallery, list) or not gallery:
            raise GalleryValidationError("At least one gallery image is required.")
        for raw in gallery:
            if not isinstance(raw, Mapping):
                raise GalleryValidationError("Gallery item is invalid.")
            item = validate_image(
                raw.get("path"),
                raw.get("data"),
                alt_value=raw.get("alt"),
                layout_value=raw.get("layout"),
                max_file_bytes=self.max_file_bytes,
                max_dimension=self.max_dimension,
            )
            if item["image"] in seen:
                raise GalleryValidationError("Gallery paths must be unique.")
            seen.add(item["image"])
            total += item["size"]
            if total > self.max_total_bytes:
                raise GalleryValidationError("Gallery total size exceeds the limit.")
            files[item["image"]] = bytes(raw["data"])
            gallery_items.append(item)
        now = self._timestamp()
        manifest = {
            "event_id": event_id,
            "poster": poster_item["image"],
            "poster_alt": poster_item["alt"],
            "poster_mime": poster_item["mime"],
            "poster_width": poster_item["width"],
            "poster_height": poster_item["height"],
            "poster_size": poster_item["size"],
            "poster_sha256": poster_item["sha256"],
            "gallery": gallery_items,
            "source_revision": source_revision,
            "created_at": now,
        }
        state = self.storage.initialize_event(
            event_id,
            manifest,
            files,
            created_at=now,
            source_revision=source_revision,
        )
        return {
            "event_id": event_id,
            "version": state["active_version"],
            "manifest": manifest,
            "manifest_sha256": compute_manifest_sha256(manifest),
        }

    def event_for_request(self, request_id: str) -> str:
        event_id = self.storage.find_request_event(request_id)
        if event_id is None:
            raise GalleryNotFoundError("Gallery replacement request was not found.")
        return _validate_event_id(event_id)

    def current_manifest(self, event_id: str) -> dict[str, Any]:
        event_id = _validate_event_id(event_id)
        state, manifest, manifest_sha = self._active(event_id)
        return {
            "event_id": event_id,
            "version": state["active_version"],
            "rollback_version": state.get("rollback_version"),
            "manifest": manifest,
            "manifest_sha256": manifest_sha,
            "backups": copy.deepcopy(state.get("backups", {})),
        }

    def _validate_replacement_images(
        self,
        active_manifest: Mapping[str, Any],
        images: Any,
        expected_image_count: Any,
        *,
        poster_override: Any = None,
    ) -> tuple[list[dict[str, Any]], dict[str, bytes]]:
        if not isinstance(expected_image_count, int) or isinstance(expected_image_count, bool) or expected_image_count < 1:
            raise GalleryValidationError("expected_image_count must be a positive integer.")
        if not isinstance(images, list):
            raise GalleryValidationError("images must be a list.")
        if len(images) != expected_image_count:
            raise GalleryValidationError("Replacement image count does not match expected_image_count.")
        active_poster = active_manifest.get("poster")
        if poster_override is not None and poster_override != active_poster:
            raise GalleryValidationError("The active event poster must be preserved.")
        seen: set[str] = set()
        if isinstance(active_poster, str):
            seen.add(active_poster)
        total = 0
        validated: list[dict[str, Any]] = []
        staged: dict[str, bytes] = {}
        for raw in images:
            if not isinstance(raw, Mapping):
                raise GalleryValidationError("Each replacement image must be an object.")
            data = raw.get("data")
            if isinstance(data, str):
                try:
                    data = base64.b64decode(data, validate=True)
                except Exception as exc:
                    raise GalleryValidationError("Image data is not valid base64.") from exc
            item = validate_image(
                raw.get("path"),
                data,
                alt_value=raw.get("alt"),
                layout_value=raw.get("layout"),
                max_file_bytes=self.max_file_bytes,
                max_dimension=self.max_dimension,
            )
            if item["image"] in seen:
                raise GalleryValidationError("Replacement image paths must be unique and must not replace the poster.")
            seen.add(item["image"])
            total += item["size"]
            if total > self.max_total_bytes:
                raise GalleryValidationError("Replacement gallery total size exceeds the limit.")
            validated.append(item)
            staged[item["image"]] = bytes(data)
        return validated, staged

    def create_replacement(
        self,
        actor: str,
        role: str,
        event_id: str,
        *,
        images: Any,
        expected_image_count: Any,
        expected_manifest_sha256: str | None,
        source_revision: str,
        expected_source_revision: str | None = None,
        poster: Any = None,
    ) -> dict[str, Any]:
        self._require_storage()
        event_id = _validate_event_id(event_id)
        if not isinstance(source_revision, str) or not source_revision.strip():
            raise GalleryValidationError("A checked-out Git revision is required.")
        if expected_source_revision is not None and expected_source_revision != source_revision:
            raise RevisionConflictError("The checked-out Git revision is stale.")
        with self._lock_for(event_id):
            state, active_manifest, active_sha = self._active(event_id)
            if expected_manifest_sha256 and expected_manifest_sha256 != active_sha:
                raise RevisionConflictError("The active gallery manifest changed. Reload and retry.")
            request_id = uuid.uuid4().hex
            backup_id = f"b-{uuid.uuid4().hex}"
            now = self._timestamp()
            active_files = self._read_version_files(event_id, state["active_version"], active_manifest)
            backup_meta = self.storage.write_backup(
                event_id,
                backup_id,
                state["active_version"],
                active_manifest,
                active_files,
                created_at=now,
            )
            try:
                verified_meta = self._verify_backup(event_id, backup_id)
                if verified_meta.get("manifest_sha256") != active_sha:
                    raise BackupVerificationError("Gallery backup manifest hash mismatch.")
                validated, staged_files = self._validate_replacement_images(
                    active_manifest,
                    images,
                    expected_image_count,
                    poster_override=poster,
                )
                self.storage.write_staging(request_id, staged_files)
                staged_manifest = {
                    "event_id": event_id,
                    "poster": active_manifest.get("poster"),
                    "poster_alt": active_manifest.get("poster_alt"),
                    "poster_mime": active_manifest.get("poster_mime"),
                    "poster_width": active_manifest.get("poster_width"),
                    "poster_height": active_manifest.get("poster_height"),
                    "poster_size": active_manifest.get("poster_size"),
                    "poster_sha256": active_manifest.get("poster_sha256"),
                    "gallery": validated,
                    "source_revision": source_revision,
                    "created_at": now,
                }
                staged_manifest = {key: value for key, value in staged_manifest.items() if value is not None}
                staged_manifest_sha = compute_manifest_sha256(staged_manifest)
                preview = {
                    "event_id": event_id,
                    "request_id": request_id,
                    "manifest": staged_manifest,
                    "manifest_sha256": staged_manifest_sha,
                    "expected_image_count": expected_image_count,
                    "image_count": len(validated),
                    "poster": staged_manifest.get("poster"),
                    "poster_preserved": True,
                    "backup_id": backup_id,
                    "backup_version_id": state["active_version"],
                    "backup_verified": True,
                    "backup_manifest_sha256": active_sha,
                    "backup_file_count": len(backup_meta.get("files", {})),
                    "staged_files": sorted(staged_files),
                }
                request = {
                    "id": request_id,
                    "event_id": event_id,
                    "requested_by": actor,
                    "requested_by_role": role,
                    "source_revision": source_revision,
                    "checked_out_revision": source_revision,
                    "current_manifest_sha256": active_sha,
                    "backup_id": backup_id,
                    "backup_version_id": state["active_version"],
                    "backup_created_at": now,
                    "status": "preview_ready",
                    "created_at": now,
                    "updated_at": now,
                    "preview": preview,
                    "approved_by": None,
                    "approved_by_role": None,
                    "approved_at": None,
                    "published_by": None,
                    "published_at": None,
                    "published_version": None,
                }
                state.setdefault("backups", {})[backup_id] = {
                    **backup_meta,
                    "status": "verified",
                    "request_id": request_id,
                }
                self.storage.save_state(event_id, state)
                self.storage.save_request(event_id, request)
                self._record(
                    actor,
                    role,
                    source_revision,
                    "gallery_replacement_previewed",
                    request_id,
                    {
                        "event_id": event_id,
                        "request_id": request_id,
                        "source_revision": source_revision,
                        "current_manifest_sha256": active_sha,
                        "manifest_sha256": staged_manifest_sha,
                        "backup_id": backup_id,
                        "backup_manifest_sha256": active_sha,
                        "backup_file_count": len(backup_meta.get("files", {})),
                        "image_count": len(validated),
                    },
                )
                return request
            except Exception:
                self._cleanup_staging(request_id)
                self.storage.delete_backup(event_id, backup_id)
                raise

    def approve_replacement(
        self,
        actor: str,
        role: str,
        event_id: str,
        request_id: str,
    ) -> dict[str, Any]:
        event_id = _validate_event_id(event_id)
        _validate_identifier(request_id, "request_id")
        with self._lock_for(event_id):
            request = self.storage.load_request(event_id, request_id)
            if request.get("requested_by") == actor:
                raise GalleryForbiddenError("Self-approval is not permitted for gallery replacement.")
            if request.get("status") != "preview_ready":
                raise GalleryError("This gallery replacement is not awaiting approval.", status=409, code="invalid_state")
            now = self._timestamp()
            request["status"] = "approved"
            request["approved_by"] = actor
            request["approved_by_role"] = role
            request["approved_at"] = now
            request["updated_at"] = now
            self.storage.save_request(event_id, request)
            self._record(
                actor,
                role,
                str(request.get("source_revision", "")),
                "gallery_replacement_approved",
                request_id,
                {
                    "event_id": event_id,
                    "request_id": request_id,
                    "source_revision": request.get("source_revision"),
                    "current_manifest_sha256": request.get("current_manifest_sha256"),
                    "manifest_sha256": request.get("preview", {}).get("manifest_sha256"),
                    "backup_id": request.get("backup_id"),
                    "requested_by": request.get("requested_by"),
                    "approved_by": actor,
                },
            )
            return request

    def _validate_publish_locked(
        self,
        event_id: str,
        request_id: str,
        source_revision: str,
    ) -> dict[str, Any]:
        request = self.storage.load_request(event_id, request_id)
        if request.get("event_id") != event_id:
            raise GalleryNotFoundError("Gallery request was not found for this event.")
        if request.get("status") != "approved" or not request.get("approved_by"):
            raise GalleryError("A named approver must sign off before publishing.", status=409, code="approval_required")
        if request.get("approved_by") == request.get("requested_by"):
            raise GalleryForbiddenError("Self-approval is not permitted for gallery replacement.")
        state, _, active_sha = self._active(event_id)
        if state.get("pending_version"):
            raise GalleryError(
                "Another gallery publication is awaiting deployment verification.",
                status=409,
                code="publication_pending",
            )
        if source_revision != request.get("source_revision"):
            raise RevisionConflictError("The checked-out Git revision changed before publish.")
        if active_sha != request.get("current_manifest_sha256"):
            raise RevisionConflictError("The active gallery manifest changed before publish.")
        backup_id = str(request.get("backup_id"))
        backup_meta = self._verify_backup(event_id, backup_id)
        if backup_meta.get("manifest_sha256") != request.get("current_manifest_sha256"):
            raise BackupVerificationError("Rollback backup is no longer valid.")
        preview = request.get("preview")
        if not isinstance(preview, dict):
            raise GalleryError("Gallery preview is missing.", status=500)
        manifest = preview.get("manifest")
        if not isinstance(manifest, dict):
            raise GalleryError("Gallery preview manifest is missing.", status=500)
        if compute_manifest_sha256(manifest) != preview.get("manifest_sha256"):
            raise GalleryValidationError("Preview manifest hash mismatch.")
        staged_files: dict[str, bytes] = {}
        for item in manifest.get("gallery", []):
            path = item["image"]
            data = self.storage.read_staging_file(request_id, path)
            if _sha256(data) != item["sha256"]:
                raise GalleryValidationError(f"Staged image hash mismatch: {path}")
            staged_files[path] = data
        poster_path = manifest.get("poster")
        if isinstance(poster_path, str) and poster_path:
            poster_bytes = self._read_version_file_for_publish(event_id, state["active_version"], poster_path, manifest)
            staged_files[poster_path] = poster_bytes
        return {
            "event_id": event_id,
            "request": request,
            "state": state,
            "manifest": manifest,
            "manifest_sha256": preview["manifest_sha256"],
            "active_sha": active_sha,
            "backup_id": backup_id,
            "files": staged_files,
        }

    def prepare_publication(
        self,
        event_id: str,
        request_id: str,
        *,
        source_revision: str,
    ) -> dict[str, Any]:
        self._require_storage()
        event_id = _validate_event_id(event_id)
        _validate_identifier(request_id, "request_id")
        with self._lock_for(event_id):
            request = self.storage.load_request(event_id, request_id)
            if request.get("event_id") != event_id:
                raise GalleryNotFoundError("Gallery request was not found for this event.")
            context = self._validate_publish_locked(event_id, request_id, source_revision)
            return {
                "event_id": event_id,
                "request": copy.deepcopy(context["request"]),
                "manifest": copy.deepcopy(context["manifest"]),
                "manifest_sha256": context["manifest_sha256"],
                "active_manifest_sha256": context["active_sha"],
                "backup_id": context["backup_id"],
                "files": dict(context["files"]),
            }

    def publish_replacement(
        self,
        actor: str,
        role: str,
        event_id: str,
        request_id: str,
        *,
        source_revision: str,
        defer_activation: bool = False,
    ) -> dict[str, Any]:
        self._require_storage()
        event_id = _validate_event_id(event_id)
        _validate_identifier(request_id, "request_id")
        with self._lock_for(event_id):
            request = self.storage.load_request(event_id, request_id)
            if request.get("event_id") != event_id:
                raise GalleryNotFoundError("Gallery request was not found for this event.")
            context = self._validate_publish_locked(event_id, request_id, source_revision)
            state = context["state"]
            manifest = context["manifest"]
            staged_files = context["files"]
            active_sha = context["active_sha"]
            backup_id = context["backup_id"]
            manifest_sha = context["manifest_sha256"]
            version_id = f"v{int(state.get('next_version', 2))}"
            self.storage.write_version(event_id, version_id, manifest, staged_files)
            previous_version = state["active_version"]
            now = self._timestamp()
            state["versions"][version_id] = {
                "manifest_sha256": manifest_sha,
                "created_at": now,
                "source_revision": source_revision,
                "files": manifest_file_hashes(manifest),
            }
            state["next_version"] = int(state.get("next_version", 2)) + 1
            if defer_activation:
                state["pending_version"] = version_id
                state["pending_request_id"] = request_id
                self.storage.save_state(event_id, state)
                request["status"] = "publication_pending"
                request["pending_version"] = version_id
                request["pending_manifest_sha256"] = manifest_sha
                request["pending_published_by"] = actor
                request["pending_published_by_role"] = role
                request["pending_published_at"] = now
                request["updated_at"] = now
                self.storage.save_request(event_id, request)
                self.storage.delete_staging(request_id)
                self._record(
                    actor,
                    role,
                    source_revision,
                    "gallery_publication_staged",
                    request_id,
                    {
                        "event_id": event_id,
                        "request_id": request_id,
                        "source_revision": source_revision,
                        "active_manifest_sha256": active_sha,
                        "manifest_sha256": manifest_sha,
                        "backup_id": backup_id,
                        "approved_by": request.get("approved_by"),
                        "requested_by": request.get("requested_by"),
                        "pending_version": version_id,
                        "image_count": len(manifest.get("gallery", [])),
                        "file_hashes": manifest_file_hashes(manifest),
                    },
                )
                return {
                    "request": request,
                    "version": version_id,
                    "rollback_version": state.get("rollback_version"),
                    "manifest": manifest,
                    "manifest_sha256": manifest_sha,
                    "backup_id": backup_id,
                    "publication_pending": True,
                    "active_version": previous_version,
                }
            state["rollback_version"] = previous_version
            state["active_version"] = version_id
            self.storage.save_state(event_id, state)
            request["status"] = "published"
            request["published_by"] = actor
            request["published_by_role"] = role
            request["published_at"] = now
            request["published_version"] = version_id
            request["published_manifest_sha256"] = manifest_sha
            request["updated_at"] = now
            self.storage.save_request(event_id, request)
            self.storage.delete_staging(request_id)
            self._record(
                actor,
                role,
                source_revision,
                "gallery_replacement_published",
                request_id,
                {
                    "event_id": event_id,
                    "request_id": request_id,
                    "source_revision": source_revision,
                    "previous_manifest_sha256": active_sha,
                    "manifest_sha256": manifest_sha,
                    "backup_id": backup_id,
                    "approved_by": request.get("approved_by"),
                    "requested_by": request.get("requested_by"),
                    "version": version_id,
                    "rollback_version": previous_version,
                    "image_count": len(manifest.get("gallery", [])),
                    "file_hashes": manifest_file_hashes(manifest),
                },
            )
            return {
                "request": request,
                "version": version_id,
                "rollback_version": previous_version,
                "manifest": manifest,
                "manifest_sha256": manifest_sha,
                "backup_id": backup_id,
            }

    def activate_publication(
        self,
        actor: str,
        role: str,
        event_id: str,
        request_id: str,
        *,
        source_revision: str,
        expected_manifest_sha256: str | None = None,
    ) -> dict[str, Any]:
        self._require_storage()
        event_id = _validate_event_id(event_id)
        _validate_identifier(request_id, "request_id")
        with self._lock_for(event_id):
            request = self.storage.load_request(event_id, request_id)
            if request.get("event_id") != event_id:
                raise GalleryNotFoundError("Gallery request was not found for this event.")
            pending_version = request.get("pending_version")
            pending_sha = request.get("pending_manifest_sha256")
            if request.get("status") == "published" and request.get("published_version") == pending_version:
                state, _, active_sha = self._active(event_id)
                if active_sha != pending_sha:
                    raise RevisionConflictError("The active gallery manifest no longer matches the verified publication.")
                return {
                    "request": request,
                    "version": pending_version,
                    "rollback_version": state.get("rollback_version"),
                    "manifest": self.storage.load_manifest(event_id, pending_version),
                    "manifest_sha256": pending_sha,
                    "backup_id": request.get("backup_id"),
                    "already_active": True,
                }
            if request.get("status") != "publication_pending" or not isinstance(pending_version, str) or not pending_version:
                raise GalleryError("No staged gallery publication is awaiting activation.", status=409, code="publication_not_pending")
            if expected_manifest_sha256 and expected_manifest_sha256 != pending_sha:
                raise RevisionConflictError("The staged gallery publication hash changed before verification.")
            state, _, active_sha = self._active(event_id)
            if active_sha != request.get("current_manifest_sha256"):
                raise RevisionConflictError("The active gallery manifest changed before verification.")
            if state.get("pending_version") != pending_version or state.get("pending_request_id") != request_id:
                raise RevisionConflictError("The staged gallery publication pointer changed before verification.")
            version_meta = state.get("versions", {}).get(pending_version)
            if not isinstance(version_meta, dict) or version_meta.get("manifest_sha256") != pending_sha:
                raise BackupVerificationError("Staged gallery publication metadata is invalid.")
            manifest = self.storage.load_manifest(event_id, pending_version)
            if compute_manifest_sha256(manifest) != pending_sha:
                raise BackupVerificationError("Staged gallery publication manifest hash mismatch.")
            self._read_version_files(event_id, pending_version, manifest)
            previous_version = state["active_version"]
            now = self._timestamp()
            state["rollback_version"] = previous_version
            state["active_version"] = pending_version
            state.pop("pending_version", None)
            state.pop("pending_request_id", None)
            self.storage.save_state(event_id, state)
            publisher = request.get("pending_published_by") or actor
            publisher_role = request.get("pending_published_by_role") or role
            request["status"] = "published"
            request["published_by"] = publisher
            request["published_by_role"] = publisher_role
            request["published_at"] = request.get("pending_published_at") or now
            request["published_version"] = pending_version
            request["published_manifest_sha256"] = pending_sha
            request["activated_by"] = actor
            request["activated_by_role"] = role
            request["activated_at"] = now
            request["updated_at"] = now
            self.storage.save_request(event_id, request)
            self.storage.delete_staging(request_id)
            self._record(
                actor,
                role,
                source_revision,
                "gallery_replacement_published",
                request_id,
                {
                    "event_id": event_id,
                    "request_id": request_id,
                    "source_revision": source_revision,
                    "previous_manifest_sha256": active_sha,
                    "manifest_sha256": pending_sha,
                    "backup_id": request.get("backup_id"),
                    "approved_by": request.get("approved_by"),
                    "requested_by": request.get("requested_by"),
                    "version": pending_version,
                    "rollback_version": previous_version,
                    "image_count": len(manifest.get("gallery", [])),
                    "file_hashes": manifest_file_hashes(manifest),
                    "activated_by": actor,
                    "publisher": publisher,
                },
            )
            return {
                "request": request,
                "version": pending_version,
                "rollback_version": previous_version,
                "manifest": manifest,
                "manifest_sha256": pending_sha,
                "backup_id": request.get("backup_id"),
            }

    def _read_version_file_for_publish(
        self,
        event_id: str,
        version_id: str,
        path: str,
        manifest: Mapping[str, Any],
    ) -> bytes:
        data = self.storage.read_version_file(event_id, version_id, path)
        expected = manifest.get("poster_sha256")
        if _sha256(data) != expected:
            raise BackupVerificationError("Poster preservation hash mismatch.")
        return data

    def rollback(
        self,
        actor: str,
        role: str,
        event_id: str,
        *,
        target_version: str | None = None,
        expected_manifest_sha256: str | None = None,
        source_revision: str,
    ) -> dict[str, Any]:
        event_id = _validate_event_id(event_id)
        with self._lock_for(event_id):
            state, active_manifest, active_sha = self._active(event_id)
            if expected_manifest_sha256 and expected_manifest_sha256 != active_sha:
                raise RevisionConflictError("The active gallery manifest changed before rollback.")
            target = target_version or state.get("rollback_version")
            if not isinstance(target, str) or not target:
                raise GalleryError("No rollback version is available.", status=409, code="rollback_unavailable")
            if target not in state.get("versions", {}):
                raise GalleryNotFoundError("Rollback version was not found.")
            target_manifest = self.storage.load_manifest(event_id, target)
            target_sha = compute_manifest_sha256(target_manifest)
            expected_target_sha = state["versions"][target].get("manifest_sha256")
            if target_sha != expected_target_sha:
                raise BackupVerificationError("Rollback manifest hash mismatch.")
            self._read_version_files(event_id, target, target_manifest)
            previous_version = state["active_version"]
            now = self._timestamp()
            state["active_version"] = target
            state["rollback_version"] = previous_version
            self.storage.save_state(event_id, state)
            self._record(
                actor,
                role,
                source_revision,
                "gallery_rolled_back",
                event_id,
                {
                    "event_id": event_id,
                    "from_version": previous_version,
                    "to_version": target,
                    "previous_manifest_sha256": active_sha,
                    "manifest_sha256": target_sha,
                    "source_revision": source_revision,
                    "rollback_version": previous_version,
                },
            )
            return {
                "event_id": event_id,
                "version": target,
                "rollback_version": previous_version,
                "manifest": target_manifest,
                "manifest_sha256": target_sha,
            }

    def _referenced_paths(self) -> dict[str, list[dict[str, str]]]:
        references: dict[str, list[dict[str, str]]] = {}
        for event_id in self.storage.list_event_ids():
            state = self.storage.load_state(event_id)
            version_ids = {
                value
                for value in (state.get("active_version"), state.get("rollback_version"))
                if isinstance(value, str) and value
            }
            for version_id in version_ids:
                manifest = self.storage.load_manifest(event_id, version_id)
                role = "active" if version_id == state.get("active_version") else "pending_rollback"
                poster = manifest.get("poster")
                for path in manifest_file_hashes(manifest):
                    references.setdefault(path, []).append(
                        {
                            "event_id": event_id,
                            "version_id": version_id,
                            "reference": role,
                            "poster": path == poster,
                        }
                    )
        return references

    def _backup_meta_from_state(self, state: Mapping[str, Any], backup_id: str) -> dict[str, Any]:
        backups = state.get("backups")
        if not isinstance(backups, dict) or backup_id not in backups:
            raise GalleryNotFoundError("Gallery backup was not found.")
        meta = backups[backup_id]
        if not isinstance(meta, dict) or meta.get("status") == "deleted":
            raise GalleryNotFoundError("Gallery backup was not found.")
        return meta

    def cleanup_preview(
        self,
        event_id: str,
        backup_id: str,
    ) -> dict[str, Any]:
        self._require_cleanup_storage()
        event_id = _validate_event_id(event_id)
        _validate_identifier(backup_id, "backup_id")
        with self._lock_for(event_id):
            state = self.storage.load_state(event_id)
            backup_meta = self._backup_meta_from_state(state, backup_id)
            if not self.storage.backup_exists(event_id, backup_id):
                raise GalleryNotFoundError("Gallery backup files were not found.")
            backup_meta = self._verify_backup(event_id, backup_id)
            created_at = self._parse_timestamp(backup_meta.get("created_at"))
            now = self._now()
            age = now - created_at
            age_days = max(0, int(age.total_seconds() // 86400))
            files = backup_meta.get("files", {})
            references = self._referenced_paths()
            version_blocked = backup_meta.get("version_id") in {
                state.get("active_version"),
                state.get("rollback_version"),
            }
            file_rows = []
            blocked_files = []
            for path, info in sorted(files.items()):
                row = {
                    "name": path,
                    "path": path,
                    "sha256": info.get("sha256"),
                    "size": info.get("size"),
                    "age_days": age_days,
                    "recoverable": True,
                }
                file_rows.append(row)
                path_references = references.get(path, [])
                non_poster_references = [ref for ref in path_references if not ref.get("poster")]
                if version_blocked and path_references:
                    blocked_files.append({"path": path, "references": path_references})
                elif non_poster_references:
                    blocked_files.append({"path": path, "references": non_poster_references})
            if version_blocked and not blocked_files:
                blocked_files.append(
                    {
                        "path": "*",
                        "references": [
                            {
                                "event_id": event_id,
                                "version_id": backup_meta.get("version_id"),
                                "reference": "pending_rollback"
                                if backup_meta.get("version_id") == state.get("rollback_version")
                                else "active",
                            }
                        ],
                    }
                )
            eligible = age >= timedelta(days=self.cleanup_days) and not blocked_files
            return {
                "event_id": event_id,
                "backup_id": backup_id,
                "backup_version_id": backup_meta.get("version_id"),
                "backup_created_at": backup_meta.get("created_at"),
                "age_days": age_days,
                "retention_days": self.cleanup_days,
                "retention_met": age >= timedelta(days=self.cleanup_days),
                "file_count": len(file_rows),
                "file_names": sorted(files),
                "files": file_rows,
                "blocked_files": blocked_files,
                "eligible": eligible,
                "recoverable": True,
                "recoverability": (
                    "Backup is readable and retained; deletion is irreversible after independent approval."
                    if eligible
                    else "Backup is retained and cannot be deleted yet."
                ),
                "safety_switch": "enabled",
            }

    def _parse_timestamp(self, value: Any) -> datetime:
        if not isinstance(value, str) or not value:
            raise GalleryError("Gallery backup timestamp is missing.", status=500)
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError as exc:
            raise GalleryError("Gallery backup timestamp is invalid.", status=500) from exc

    def request_cleanup(
        self,
        actor: str,
        role: str,
        event_id: str,
        backup_id: str,
        *,
        reason: str | None = None,
        source_revision: str = "",
    ) -> dict[str, Any]:
        self._require_cleanup_storage()
        event_id = _validate_event_id(event_id)
        _validate_identifier(backup_id, "backup_id")
        with self._lock_for(event_id):
            preview = self.cleanup_preview(event_id, backup_id)
            if not preview["retention_met"]:
                raise RetentionError(
                    f"Gallery backup must be retained for at least {self.cleanup_days} days before cleanup."
                )
            if preview["blocked_files"]:
                raise CleanupBlockedError("Gallery backup files are still referenced by an active event or pending rollback.")
            state, _, active_sha = self._active(event_id)
            backup_meta = self._backup_meta_from_state(state, backup_id)
            now = self._timestamp()
            request_id = uuid.uuid4().hex
            approval = {
                "action": "cleanup_requested",
                "actor": actor,
                "role": role,
                "utc_timestamp": now,
            }
            request = {
                "id": request_id,
                "event_id": event_id,
                "backup_id": backup_id,
                "backup_version_id": backup_meta.get("version_id"),
                "reason": reason,
                "status": "pending_approval",
                "requested_by": actor,
                "requested_by_role": role,
                "requested_at": now,
                "approved_by": None,
                "approved_by_role": None,
                "approved_at": None,
                "source_revision": source_revision,
                "active_manifest_sha256": active_sha,
                "preview": preview,
                "approvals": [approval],
                "deleted_files": [],
                "deleted_hashes": [],
            }
            self.storage.save_cleanup(request)
            self._record(
                actor,
                role,
                source_revision,
                "gallery_cleanup_requested",
                request_id,
                {
                    "event_id": event_id,
                    "request_id": request_id,
                    "backup_id": backup_id,
                    "source_revision": source_revision,
                    "active_manifest_sha256": active_sha,
                    "file_count": preview["file_count"],
                    "files": preview["files"],
                    "age_days": preview["age_days"],
                    "retention_days": self.cleanup_days,
                    "approvals": [approval],
                },
            )
            return request

    def approve_cleanup(
        self,
        actor: str,
        role: str,
        request_id: str,
        *,
        source_revision: str = "",
    ) -> dict[str, Any]:
        self._require_cleanup_storage()
        _validate_identifier(request_id, "request_id")
        request = self.storage.load_cleanup(request_id)
        event_id = _validate_event_id(request.get("event_id"))
        with self._lock_for(event_id):
            request = self.storage.load_cleanup(request_id)
            if request.get("status") != "pending_approval":
                raise GalleryError("This gallery cleanup request is not pending.", status=409, code="invalid_state")
            if request.get("requested_by") == actor:
                raise GalleryForbiddenError("A fresh, independent second approval is required for destructive cleanup.")
            approvals = list(request.get("approvals", []))
            if any(item.get("actor") == actor for item in approvals):
                raise GalleryForbiddenError("A fresh, independent second approval is required for destructive cleanup.")
            backup_id = str(request.get("backup_id"))
            preview = self.cleanup_preview(event_id, backup_id)
            if not preview["retention_met"]:
                raise RetentionError(
                    f"Gallery backup must be retained for at least {self.cleanup_days} days before cleanup."
                )
            if preview["blocked_files"]:
                raise CleanupBlockedError("Gallery backup files are still referenced by an active event or pending rollback.")
            state, active_manifest, active_sha = self._active(event_id)
            backup_meta = self._verify_backup(event_id, backup_id)
            version_id = backup_meta.get("version_id")
            now = self._timestamp()
            approval = {
                "action": "cleanup_approved",
                "actor": actor,
                "role": role,
                "utc_timestamp": now,
            }
            approvals.append(approval)
            deleted_files = [
                {"name": path, "path": path, "sha256": info.get("sha256"), "size": info.get("size")}
                for path, info in sorted(backup_meta.get("files", {}).items())
            ]
            deleted_hashes = sorted({item["sha256"] for item in deleted_files if item.get("sha256")})
            version_deletable = (
                isinstance(version_id, str)
                and version_id not in {state.get("active_version"), state.get("rollback_version")}
            )
            self.storage.delete_backup(event_id, backup_id)
            if version_deletable:
                self.storage.delete_version(event_id, version_id)
                state["versions"].pop(version_id, None)
            state["backups"][backup_id] = {
                **backup_meta,
                "status": "deleted",
                "deleted_at": now,
                "deleted_by": actor,
                "deleted_hashes": deleted_hashes,
                "approvals": approvals,
            }
            self.storage.save_state(event_id, state)
            self._verify_active_after_cleanup(event_id)
            request["status"] = "completed"
            request["approved_by"] = actor
            request["approved_by_role"] = role
            request["approved_at"] = now
            request["deleted_at"] = now
            request["deleted_files"] = deleted_files
            request["deleted_hashes"] = deleted_hashes
            request["approvals"] = approvals
            request["version_deleted"] = version_deletable
            request["post_cleanup_active_manifest_sha256"] = active_sha
            self.storage.save_cleanup(request)
            self._record(
                actor,
                role,
                source_revision,
                "gallery_cleanup_completed",
                request_id,
                {
                    "event_id": event_id,
                    "request_id": request_id,
                    "backup_id": backup_id,
                    "source_revision": source_revision,
                    "active_manifest_sha256": active_sha,
                    "deleted_at": now,
                    "deleted_files": deleted_files,
                    "deleted_hashes": deleted_hashes,
                    "approvals": approvals,
                    "version_deleted": version_deletable,
                },
            )
            return request

    def _verify_active_after_cleanup(self, event_id: str) -> None:
        state, manifest, _ = self._active(event_id)
        self._read_version_files(event_id, state["active_version"], manifest)
        for other_event in self.storage.list_event_ids():
            other_state = self.storage.load_state(other_event)
            other_manifest = self.storage.load_manifest(other_event, other_state["active_version"])
            self._read_version_files(other_event, other_state["active_version"], other_manifest)
