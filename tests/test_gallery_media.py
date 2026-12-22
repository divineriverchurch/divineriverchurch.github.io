"""pytest tests for Stage 6 - atomic gallery backup, replacement, and cleanup gate (AT23-AT28)."""

from __future__ import annotations

import base64
import json
import struct
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from admin_worker.app import AdminAPI
from admin_worker.audit import AuditLog
from admin_worker.auth import AdminConfig
from admin_worker.gallery_media import GalleryService, LocalGalleryStorage

EVENT = "event-one"
EDITOR = "editor@example.test"
APPROVER = "approver@example.test"
ADMIN = "admin@example.test"
SECOND_ADMIN = "second-admin@example.test"
DEVELOPER = "developer@example.test"
AUTOMATION = "automation@example.test"
ROLE_MAP = {
    EDITOR: "media_editor",
    APPROVER: "content_approver",
    ADMIN: "administrator",
    SECOND_ADMIN: "administrator",
    DEVELOPER: "developer",
    AUTOMATION: "automation",
}
CSRF_SECRET = "stage6-csrf-secret-0123456789abcdef"
SOURCE_REVISION = "rev-1"
T0 = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, value: datetime = T0) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value

    def advance(self, *, days: int = 0, seconds: int = 0) -> None:
        self.value = self.value + timedelta(days=days, seconds=seconds)


def png(width: int = 2, height: int = 2, color: int = 1) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    row = b"\x00" + bytes([color % 256, (color * 3) % 256, (color * 7) % 256]) * width
    raw = row * height
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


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


def replacement_payload(
    active_sha: str,
    items: list[dict],
    *,
    expected_count: int | None = None,
    source_revision: str = SOURCE_REVISION,
) -> dict:
    return {
        "event_id": EVENT,
        "expected_manifest_sha256": active_sha,
        "expected_source_revision": source_revision,
        "expected_image_count": len(items) if expected_count is None else expected_count,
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


class CorruptingStorage(LocalGalleryStorage):
    corrupt_next_backup = False

    def write_backup(self, event_id, backup_id, version_id, manifest, files, *, created_at):
        meta = super().write_backup(event_id, backup_id, version_id, manifest, files, created_at=created_at)
        if self.corrupt_next_backup:
            path = self.backup_file_path(event_id, backup_id, sorted(meta["files"])[0])
            path.write_bytes(b"corrupted backup")
            self.corrupt_next_backup = False
        return meta


def make_harness(
    tmp_path: Path,
    *,
    storage_cls=LocalGalleryStorage,
    private_backups_enabled: bool = True,
    max_file_bytes: int = 5000,
    max_total_bytes: int = 50000,
) -> dict:
    clock = Clock()
    audit = AuditLog(clock=clock)
    storage = storage_cls(tmp_path / "gallery", private_backups_enabled=private_backups_enabled)
    service = GalleryService(
        storage,
        audit=audit,
        clock=clock,
        max_file_bytes=max_file_bytes,
        max_total_bytes=max_total_bytes,
        max_dimension=1000,
    )
    cfg = AdminConfig(
        environment="local",
        auth_mode="mock",
        role_map=ROLE_MAP,
        csrf_secret=CSRF_SECRET,
        source_revision=SOURCE_REVISION,
        clock=clock,
    )
    api = AdminAPI(
        cfg,
        audit=audit,
        gallery=service,
        environ={"ADMIN_ENV": "local"},
    )
    return {"clock": clock, "audit": audit, "storage": storage, "service": service, "api": api, "cfg": cfg}


def seed_event(service: GalleryService) -> dict:
    return service.initialize_event(
        EVENT,
        poster_path="assets/images/events/poster.png",
        poster_alt="Event poster",
        poster_data=png(2, 2, 1),
        gallery=[
            {"path": "assets/images/events/old-one.png", "alt": "Old one", "layout": "portrait", "data": png(2, 2, 2)},
            {"path": "assets/images/events/old-two.png", "alt": "Old two", "layout": "wide", "data": png(2, 2, 3)},
        ],
        source_revision=SOURCE_REVISION,
    )


def headers(email: str, csrf: str | None = None) -> dict[str, str]:
    result = {"X-Mock-Email": email}
    if csrf is not None:
        result["X-CSRF-Token"] = csrf
    return result


def session(api: AdminAPI, email: str) -> str:
    response = api.handle("POST", "/admin/session", headers(email))
    assert response.status == 200, response.body
    return response.body["csrf_token"]


def post(api: AdminAPI, email: str, csrf: str, path: str, payload: dict) -> object:
    return api.handle(
        "POST",
        path,
        headers(email, csrf),
        json.dumps(payload).encode("utf-8"),
    )


def request_replacement(api: AdminAPI, active_sha: str, items: list[dict], **kwargs) -> object:
    csrf = session(api, EDITOR)
    return post(api, EDITOR, csrf, "/admin/gallery/replacements", replacement_payload(active_sha, items, **kwargs))


def approve_request(api: AdminAPI, request_id: str, email: str = APPROVER) -> object:
    csrf = session(api, email)
    return post(api, email, csrf, f"/admin/gallery/replacements/{request_id}/approve", {"event_id": EVENT})


def publish_request(api: AdminAPI, request_id: str, email: str = EDITOR) -> object:
    csrf = session(api, email)
    return post(api, email, csrf, f"/admin/gallery/replacements/{request_id}/publish", {"event_id": EVENT})


def publish_flow(harness: dict, active_sha: str, items: list[dict]) -> tuple[dict, dict]:
    api = harness["api"]
    created = request_replacement(api, active_sha, items)
    assert created.status == 201, created.body
    request = created.body["replacement"]
    approved = approve_request(api, request["id"])
    assert approved.status == 200, approved.body
    published = publish_request(api, request["id"])
    assert published.status == 200, published.body
    return request, published.body


def active_bytes(storage: LocalGalleryStorage, current: dict) -> dict[str, bytes]:
    manifest = current["manifest"]
    paths = [manifest["poster"], *[item["image"] for item in manifest["gallery"]]]
    return {path: storage.read_version_file(EVENT, current["version"], path) for path in paths}


def test_at23_corrupted_or_unreadable_backup_fails_without_changing_active_manifest(tmp_path):
    harness = make_harness(tmp_path, storage_cls=CorruptingStorage)
    storage = harness["storage"]
    service = harness["service"]
    api = harness["api"]
    seed = seed_event(service)
    active_sha = seed["manifest_sha256"]
    before = active_bytes(storage, service.current_manifest(EVENT))

    storage.corrupt_next_backup = True
    response = request_replacement(api, active_sha, image_items("new"))
    assert response.status == 409
    assert response.body["error"]["code"] == "gallery_backup_failed"
    assert service.current_manifest(EVENT)["manifest_sha256"] == active_sha
    assert active_bytes(storage, service.current_manifest(EVENT)) == before
    state = storage.load_state(EVENT)
    assert state["active_version"] == "v1"
    assert state["backups"] == {}
    assert sorted(state["versions"]) == ["v1"]
    assert not (storage.root / "staging").exists() or not any((storage.root / "staging").iterdir())

    original_read = storage.read_backup_file

    def unreadable(*args, **kwargs):
        raise OSError("simulated unreadable backup")

    storage.read_backup_file = unreadable
    response = request_replacement(api, active_sha, image_items("new-unreadable"))
    storage.read_backup_file = original_read
    assert response.status == 409
    assert response.body["error"]["code"] == "gallery_backup_failed"
    assert service.current_manifest(EVENT)["manifest_sha256"] == active_sha
    assert active_bytes(storage, service.current_manifest(EVENT)) == before
    state = storage.load_state(EVENT)
    assert state["active_version"] == "v1"
    assert state["backups"] == {}
    assert sorted(state["versions"]) == ["v1"]


def test_at24_invalid_images_are_rejected_and_active_media_stays_unchanged(tmp_path):
    harness = make_harness(tmp_path, max_file_bytes=300, max_total_bytes=1000)
    storage = harness["storage"]
    service = harness["service"]
    api = harness["api"]
    seed = seed_event(service)
    active_sha = seed["manifest_sha256"]
    before = active_bytes(storage, service.current_manifest(EVENT))
    valid = image_items("valid", 1)[0]
    assert len(valid["data"]) < 300

    cases = [
        ("missing", replacement_payload(active_sha, [valid], expected_count=2)),
        ("oversized", replacement_payload(active_sha, [{**valid, "data": valid["data"] + b"\x00" * 400}])),
        ("traversal", replacement_payload(active_sha, [{**valid, "path": "../escape.png"}])),
        (
            "forged",
            replacement_payload(active_sha, [{**valid, "path": "assets/images/events/evil.jpg", "data": b"not-an-image"}]),
        ),
        (
            "mime-mismatch",
            replacement_payload(active_sha, [{**valid, "path": "assets/images/events/evil.jpg"}]),
        ),
    ]
    for name, payload in cases:
        csrf = session(api, EDITOR)
        response = post(api, EDITOR, csrf, "/admin/gallery/replacements", payload)
        assert response.status == 422, (name, response.body)
        assert response.body["error"]["code"] == "gallery_validation_failed"
        assert service.current_manifest(EVENT)["manifest_sha256"] == active_sha, name
        assert active_bytes(storage, service.current_manifest(EVENT)) == before, name
        state = storage.load_state(EVENT)
        assert state["active_version"] == "v1", name
        assert state["backups"] == {}, name
        assert sorted(state["versions"]) == ["v1"], name
        assert not (storage.root / "staging").exists() or not any((storage.root / "staging").iterdir()), name


def test_at25_approved_replacement_publishes_atomically_with_verified_rollback(tmp_path):
    harness = make_harness(tmp_path)
    storage = harness["storage"]
    service = harness["service"]
    api = harness["api"]
    audit = harness["audit"]
    seed = seed_event(service)
    original_sha = seed["manifest_sha256"]
    old_poster = seed["manifest"]["poster"]
    old_bytes = active_bytes(storage, service.current_manifest(EVENT))
    new_items = image_items("new", 2, color=30)
    new_bytes = {item["path"]: item["data"] for item in new_items}

    created = request_replacement(api, original_sha, new_items)
    assert created.status == 201
    request = created.body["replacement"]
    request_id = request["id"]
    backup_id = request["backup_id"]
    assert request["status"] == "preview_ready"
    assert request["preview"]["poster_preserved"] is True
    assert request["preview"]["backup_verified"] is True
    assert request["preview"]["manifest_sha256"] != original_sha
    assert request["source_revision"] == SOURCE_REVISION
    assert request["current_manifest_sha256"] == original_sha
    assert service.current_manifest(EVENT)["manifest_sha256"] == original_sha
    assert storage.backup_exists(EVENT, backup_id)
    backup = storage.load_backup(EVENT, backup_id)
    assert backup["manifest_sha256"] == original_sha
    assert set(backup["files"]) == set(old_bytes)
    for path, data in old_bytes.items():
        assert storage.read_backup_file(EVENT, backup_id, path) == data
    state = storage.load_state(EVENT)
    assert state["backups"][backup_id]["status"] == "verified"

    self_approval = approve_request(api, request_id, EDITOR)
    assert self_approval.status == 403
    assert storage.load_request(EVENT, request_id)["status"] == "preview_ready"

    approved = approve_request(api, request_id)
    assert approved.status == 200
    assert approved.body["replacement"]["status"] == "approved"
    assert approved.body["replacement"]["approved_by"] == APPROVER

    published = publish_request(api, request_id)
    assert published.status == 200
    published_sha = published.body["manifest_sha256"]
    assert published.body["rollback_version"] == "v1"
    current = service.current_manifest(EVENT)
    assert current["version"] == "v2"
    assert current["manifest_sha256"] == published_sha
    assert current["rollback_version"] == "v1"
    assert current["manifest"]["poster"] == old_poster
    assert [item["image"] for item in current["manifest"]["gallery"]] == [item["path"] for item in new_items]
    assert storage.read_version_file(EVENT, "v2", old_poster) == old_bytes[old_poster]
    for path, data in new_bytes.items():
        assert storage.read_version_file(EVENT, "v2", path) == data
    assert storage.backup_exists(EVENT, backup_id)
    state = storage.load_state(EVENT)
    assert state["backups"][backup_id]["status"] == "verified"
    assert sorted(state["versions"]) == ["v1", "v2"]

    assert [entry.action for entry in audit.entries] == [
        "gallery_replacement_previewed",
        "gallery_replacement_approved",
        "gallery_replacement_published",
    ]
    assert audit.verify() is True
    preview_meta = audit.entries[0].metadata
    assert preview_meta["source_revision"] == SOURCE_REVISION
    assert preview_meta["current_manifest_sha256"] == original_sha
    assert preview_meta["backup_id"] == backup_id
    assert audit.entries[1].metadata["approved_by"] == APPROVER
    publish_meta = audit.entries[2].metadata
    assert publish_meta["manifest_sha256"] == published_sha
    assert publish_meta["rollback_version"] == "v1"
    assert publish_meta["backup_id"] == backup_id

    admin_csrf = session(api, ADMIN)
    rolled_back = post(
        api,
        ADMIN,
        admin_csrf,
        "/admin/gallery/rollback",
        {"event_id": EVENT, "expected_manifest_sha256": published_sha},
    )
    assert rolled_back.status == 200, rolled_back.body
    assert rolled_back.body["rollback"]["manifest_sha256"] == original_sha
    restored = service.current_manifest(EVENT)
    assert restored["version"] == "v1"
    assert restored["rollback_version"] == "v2"
    assert restored["manifest_sha256"] == original_sha
    assert active_bytes(storage, restored) == old_bytes
    assert storage.backup_exists(EVENT, backup_id)
    assert audit.entries[-1].action == "gallery_rolled_back"
    assert audit.verify() is True


def test_at26_cleanup_before_90_days_is_rejected_even_for_admin(tmp_path):
    harness = make_harness(tmp_path)
    storage = harness["storage"]
    service = harness["service"]
    api = harness["api"]
    clock = harness["clock"]
    seed = seed_event(service)
    request, _ = publish_flow(harness, seed["manifest_sha256"], image_items("new", 2, color=40))
    backup_id = request["backup_id"]

    clock.advance(days=89)
    admin_csrf = session(api, ADMIN)
    preview = post(
        api,
        ADMIN,
        admin_csrf,
        "/admin/gallery/cleanup/preview",
        {"event_id": EVENT, "backup_id": backup_id},
    )
    assert preview.status == 200, preview.body
    assert preview.body["preview"]["age_days"] == 89
    assert preview.body["preview"]["retention_met"] is False
    assert preview.body["preview"]["eligible"] is False

    requested = post(
        api,
        ADMIN,
        admin_csrf,
        "/admin/gallery/cleanup/requests",
        {"event_id": EVENT, "backup_id": backup_id, "reason": "too early"},
    )
    assert requested.status == 409
    assert requested.body["error"]["code"] == "retention_not_met"
    assert storage.backup_exists(EVENT, backup_id)
    cleanups = storage.root / "cleanups"
    assert not cleanups.exists() or not any(cleanups.iterdir())


def test_at27_cleanup_requires_90_days_and_independent_second_approval(tmp_path):
    harness = make_harness(tmp_path)
    storage = harness["storage"]
    service = harness["service"]
    api = harness["api"]
    audit = harness["audit"]
    clock = harness["clock"]
    seed = seed_event(service)
    first_request, first_publish = publish_flow(harness, seed["manifest_sha256"], image_items("first", 2, color=50))
    first_backup = first_request["backup_id"]
    second_request, second_publish = publish_flow(harness, first_publish["manifest_sha256"], image_items("second", 2, color=60))
    second_backup = second_request["backup_id"]
    active_sha = second_publish["manifest_sha256"]
    active_before = active_bytes(storage, service.current_manifest(EVENT))
    first_backup_meta = storage.load_backup(EVENT, first_backup)
    assert "assets/images/events/old-one.png" in first_backup_meta["files"]

    clock.advance(days=91)
    admin_csrf = session(api, ADMIN)
    preview = post(
        api,
        ADMIN,
        admin_csrf,
        "/admin/gallery/cleanup/preview",
        {"event_id": EVENT, "backup_id": first_backup},
    )
    assert preview.status == 200, preview.body
    body = preview.body["preview"]
    assert body["age_days"] == 91
    assert body["retention_met"] is True
    assert body["eligible"] is True
    assert body["blocked_files"] == []
    assert body["file_count"] == len(first_backup_meta["files"])
    assert "assets/images/events/old-one.png" in [row["name"] for row in body["files"]]

    rollback_preview = post(
        api,
        ADMIN,
        admin_csrf,
        "/admin/gallery/cleanup/preview",
        {"event_id": EVENT, "backup_id": second_backup},
    )
    assert rollback_preview.status == 200, rollback_preview.body
    assert rollback_preview.body["preview"]["eligible"] is False
    assert rollback_preview.body["preview"]["blocked_files"]

    requested = post(
        api,
        ADMIN,
        admin_csrf,
        "/admin/gallery/cleanup/requests",
        {"event_id": EVENT, "backup_id": first_backup, "reason": "retention expired"},
    )
    assert requested.status == 202, requested.body
    cleanup = requested.body["cleanup"]
    cleanup_id = cleanup["id"]
    assert cleanup["status"] == "pending_approval"
    assert cleanup["requested_by"] == ADMIN
    assert len(cleanup["approvals"]) == 1
    assert storage.backup_exists(EVENT, first_backup)

    self_approval = post(api, ADMIN, admin_csrf, f"/admin/gallery/cleanup/requests/{cleanup_id}/approve", {})
    assert self_approval.status == 403
    assert storage.backup_exists(EVENT, first_backup)
    assert storage.load_cleanup(cleanup_id)["status"] == "pending_approval"

    blocked_request = post(
        api,
        ADMIN,
        admin_csrf,
        "/admin/gallery/cleanup/requests",
        {"event_id": EVENT, "backup_id": second_backup},
    )
    assert blocked_request.status == 409
    assert blocked_request.body["error"]["code"] == "cleanup_blocked"
    assert storage.backup_exists(EVENT, second_backup)

    second_csrf = session(api, SECOND_ADMIN)
    approved = post(api, SECOND_ADMIN, second_csrf, f"/admin/gallery/cleanup/requests/{cleanup_id}/approve", {})
    assert approved.status == 200, approved.body
    completed = approved.body["cleanup"]
    assert completed["status"] == "completed"
    assert completed["approved_by"] == SECOND_ADMIN
    assert [item["actor"] for item in completed["approvals"]] == [ADMIN, SECOND_ADMIN]
    assert completed["deleted_at"] == completed["approved_at"]
    assert completed["deleted_hashes"] == sorted(
        {info["sha256"] for info in first_backup_meta["files"].values() if info.get("sha256")}
    )
    assert [item["path"] for item in completed["deleted_files"]] == sorted(first_backup_meta["files"])
    assert not storage.backup_exists(EVENT, first_backup)
    assert storage.backup_exists(EVENT, second_backup)
    state = storage.load_state(EVENT)
    assert state["backups"][first_backup]["status"] == "deleted"
    assert state["backups"][first_backup]["deleted_hashes"] == completed["deleted_hashes"]
    assert state["backups"][first_backup]["approvals"] == completed["approvals"]
    assert state["active_version"] == "v3"
    assert service.current_manifest(EVENT)["manifest_sha256"] == active_sha
    assert active_bytes(storage, service.current_manifest(EVENT)) == active_before

    cleanup_entries = [entry for entry in audit.entries if entry.action.startswith("gallery_cleanup_")]
    assert [entry.action for entry in cleanup_entries] == [
        "gallery_cleanup_requested",
        "gallery_cleanup_completed",
    ]
    completed_meta = cleanup_entries[-1].metadata
    assert completed_meta["deleted_hashes"] == completed["deleted_hashes"]
    assert completed_meta["deleted_at"] == completed["deleted_at"]
    assert completed_meta["approvals"] == completed["approvals"]
    assert audit.verify() is True


def test_cleanup_safety_switch_disables_destructive_cleanup(tmp_path):
    harness = make_harness(tmp_path)
    storage = harness["storage"]
    service = harness["service"]
    api = harness["api"]
    clock = harness["clock"]
    seed = seed_event(service)
    request, _ = publish_flow(harness, seed["manifest_sha256"], image_items("new", 2, color=70))
    backup_id = request["backup_id"]
    clock.advance(days=91)
    storage.private_backups_enabled = False
    admin_csrf = session(api, ADMIN)
    preview = post(
        api,
        ADMIN,
        admin_csrf,
        "/admin/gallery/cleanup/preview",
        {"event_id": EVENT, "backup_id": backup_id},
    )
    assert preview.status == 503
    assert preview.body["error"]["code"] == "cleanup_disabled"
    requested = post(
        api,
        ADMIN,
        admin_csrf,
        "/admin/gallery/cleanup/requests",
        {"event_id": EVENT, "backup_id": backup_id},
    )
    assert requested.status == 503
    assert requested.body["error"]["code"] == "cleanup_disabled"
    assert storage.backup_exists(EVENT, backup_id)


def test_at28_stale_revision_and_concurrent_publish_are_serialized(tmp_path):
    harness = make_harness(tmp_path)
    storage = harness["storage"]
    service = harness["service"]
    api = harness["api"]
    audit = harness["audit"]
    seed = seed_event(service)
    active_sha = seed["manifest_sha256"]

    first = request_replacement(api, active_sha, image_items("one", 2, color=80))
    second = request_replacement(api, active_sha, image_items("two", 2, color=90))
    assert first.status == 201 and second.status == 201
    first_id = first.body["replacement"]["id"]
    second_id = second.body["replacement"]["id"]
    first_sha = first.body["replacement"]["preview"]["manifest_sha256"]
    second_sha = second.body["replacement"]["preview"]["manifest_sha256"]
    assert approve_request(api, first_id).status == 200
    assert approve_request(api, second_id).status == 200

    def publish(request_id: str) -> object:
        return publish_request(api, request_id)

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(publish, [first_id, second_id]))
    statuses = sorted(response.status for response in responses)
    assert statuses == [200, 409]
    failure = next(response for response in responses if response.status == 409)
    assert failure.body["error"]["code"] == "revision_conflict"
    success = next(response for response in responses if response.status == 200)
    current = service.current_manifest(EVENT)
    assert current["manifest_sha256"] in {first_sha, second_sha}
    assert current["manifest_sha256"] == success.body["manifest_sha256"]
    assert current["version"] == "v2"
    request_statuses = sorted(
        storage.load_request(EVENT, request_id)["status"] for request_id in [first_id, second_id]
    )
    assert request_statuses == ["approved", "published"]
    assert audit.verify() is True

    stale_harness = make_harness(tmp_path / "stale")
    stale_service = stale_harness["service"]
    stale_api = stale_harness["api"]
    stale_seed = seed_event(stale_service)
    stale_request = request_replacement(
        stale_api, stale_seed["manifest_sha256"], image_items("stale", 2, color=100)
    )
    assert stale_request.status == 201
    stale_id = stale_request.body["replacement"]["id"]
    assert approve_request(stale_api, stale_id).status == 200
    stale_api.config = replace(stale_api.config, source_revision="rev-2")
    stale_publish = publish_request(stale_api, stale_id)
    assert stale_publish.status == 409
    assert stale_publish.body["error"]["code"] == "revision_conflict"
    assert stale_service.current_manifest(EVENT)["manifest_sha256"] == stale_seed["manifest_sha256"]

    wrong_base = request_replacement(
        stale_api,
        "0" * 64,
        image_items("wrong-base", 2, color=110),
        source_revision="rev-2",
    )
    assert wrong_base.status == 409
    assert wrong_base.body["error"]["code"] == "revision_conflict"
    assert stale_service.current_manifest(EVENT)["manifest_sha256"] == stale_seed["manifest_sha256"]
