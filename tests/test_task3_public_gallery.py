#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from admin_worker.github_app import GitHubAppAdapter
from admin_worker.public_gallery import build_public_gallery_update

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_task3_public_gallery_update_is_scoped_and_preserves_poster():
    first = b"first-image"
    second = b"second-image"
    events = {
        "events": [
            {
                "id": "his-touch-worship-experience-2026",
                "title": "His Touch",
                "media": {
                    "poster": "assets/images/events/original-poster.jpeg",
                    "gallery": [{"image": "old.jpeg", "alt": "old", "layout": "portrait"}],
                },
            },
            {"id": "other-event", "title": "Other", "media": {"poster": "other.jpeg", "gallery": []}},
        ]
    }
    manifest = {
        "poster": "assets/images/events/original-poster.jpeg",
        "gallery": [
            {"image": "new-one.png", "alt": "New one", "layout": "portrait", "sha256": _sha(first)},
            {"image": "new-two.png", "alt": "New two", "layout": "wide", "sha256": _sha(second)},
        ],
    }
    files = {"new-one.png": first, "new-two.png": second}

    payload = build_public_gallery_update(
        events,
        "his-touch-worship-experience-2026",
        manifest,
        files.__getitem__,
        request_id="opaque123",
        source_commit_sha="abc123",
    )

    target = payload["events"]["events"][0]
    assert target["media"]["poster"] == "assets/images/events/original-poster.jpeg"
    assert [row["image"] for row in target["media"]["gallery"]] == [
        "assets/images/events/his-touch-worship-experience-2026/new-one.png",
        "assets/images/events/his-touch-worship-experience-2026/new-two.png",
    ]
    assert payload["events"]["events"][1] == events["events"][1]
    assert payload["request_id"] == "opaque123"
    assert payload["source_commit_sha"] == "abc123"
    assert set(payload["files"]) == {
        "src/assets/images/events/his-touch-worship-experience-2026/new-one.png",
        "src/assets/images/events/his-touch-worship-experience-2026/new-two.png",
    }
    assert payload["file_sha256"][
        "src/assets/images/events/his-touch-worship-experience-2026/new-one.png"
    ] == _sha(first)


def test_task3_gallery_pr_payload_is_allow_listed_and_opaque():
    class Transport:
        def __init__(self):
            self.requests = []

        def request(self, method, url, headers, payload=None):
            self.requests.append((method, url, dict(headers), payload))
            if url.endswith("/access_tokens"):
                return 201, {"token": "installation-token"}
            if "/git/ref/heads/" in url:
                return 200, {"object": {"sha": "base-sha"}}
            if url.endswith("/git/refs"):
                return 201, {"ref": "refs/heads/approved-update/opaque123"}
            if "/contents/" in url:
                return 201, {"commit": {"sha": "file-sha"}}
            if url.endswith("/pulls"):
                return 201, {"number": 12, "html_url": "https://github.com/x/y/pull/12"}
            raise AssertionError(url)

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    transport = Transport()
    adapter = GitHubAppAdapter(
        app_id="1",
        installation_id="2",
        private_key=private_pem,
        repository="owner/repo",
        base_branch="main",
        transport=transport,
    )
    payload = {
        "request_id": "opaque123",
        "event_id": "event-1",
        "manifest_sha256": "manifest-hash",
        "source_commit_sha": "base-sha",
        "events": {"events": [{"id": "event-1", "media": {"gallery": []}}]},
        "files": {"src/assets/images/events/event-1/new.png": b"image-bytes"},
        "file_sha256": {},
    }
    result = adapter.create_gallery_pr(payload)

    assert result.branch == "approved-update/opaque123"
    assert result.pr_number == 12
    pull = transport.requests[-1][3]
    assert pull["base"] == "main"
    assert pull["head"] == "approved-update/opaque123"
    assert pull["draft"] is True
    assert "opaque123" in pull["title"]
    assert "manifest-hash" in pull["body"]
    committed = [
        payload
        for method, url, headers, payload in transport.requests
        if "/contents/" in url
    ]
    assert any(
        base64.b64decode(item["content"]).startswith(b"{")
        for item in committed
    )
    assert all(
        "editor@" not in json.dumps(item)
        for item in committed
    )


def test_task3_isolated_apply_build_and_rollback_rehearsal(tmp_path):
    import hashlib
    import shutil
    import subprocess
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    from admin_worker.audit import AuditLog
    from admin_worker.gallery_media import GalleryService, LocalGalleryStorage

    event_id = "his-touch-worship-experience-2026"
    site = tmp_path / "site"
    site.mkdir()
    shutil.copy2(PROJECT_ROOT / "build.py", site / "build.py")
    shutil.copytree(PROJECT_ROOT / "scripts", site / "scripts")
    shutil.copytree(PROJECT_ROOT / "src", site / "src")

    events_path = site / "src" / "data" / "events.json"
    original_events_bytes = events_path.read_bytes()
    events_payload = json.loads(original_events_bytes)
    event = next(item for item in events_payload["events"] if item["id"] == event_id)
    poster_rel = event["media"]["poster"]
    poster_bytes = (site / "src" / poster_rel).read_bytes()
    old_gallery = event["media"]["gallery"]
    old_gallery_bytes = {
        item["image"]: (site / "src" / item["image"]).read_bytes()
        for item in old_gallery
    }

    storage = LocalGalleryStorage(tmp_path / "private", private_backups_enabled=True)
    service = GalleryService(
        storage,
        audit=AuditLog(clock=lambda: datetime(2026, 12, 23, tzinfo=timezone.utc)),
        clock=lambda: datetime(2026, 12, 23, tzinfo=timezone.utc),
    )
    service.initialize_event(
        event_id,
        poster_path=poster_rel,
        poster_alt=event["media"].get("poster_alt", "Poster"),
        poster_data=poster_bytes,
        gallery=[
            {
                "path": item["image"],
                "alt": item["alt"],
                "layout": item.get("layout", "portrait"),
                "data": old_gallery_bytes[item["image"]],
            }
            for item in old_gallery
        ],
        source_revision="source-revision-1",
    )
    active_sha = service.current_manifest(event_id)["manifest_sha256"]

    new_items = []
    for index, source in enumerate(sorted(old_gallery_bytes)[:2], start=1):
        new_items.append(
            {
                "path": f"assets/images/events/task3-new-{index}.jpeg",
                "alt": f"Task 3 fixture image {index}",
                "layout": "portrait",
                "data": old_gallery_bytes[source],
            }
        )

    request = service.create_replacement(
        "editor@example.invalid",
        "media_editor",
        event_id,
        images=new_items,
        expected_image_count=2,
        expected_manifest_sha256=active_sha,
        source_revision="source-revision-1",
        expected_source_revision="source-revision-1",
    )
    assert request["preview"]["backup_verified"] is True
    approved = service.approve_replacement(
        "approver@example.invalid",
        "content_approver",
        event_id,
        request["id"],
    )
    assert approved["status"] == "approved"
    published = service.publish_replacement(
        "editor@example.invalid",
        "media_editor",
        event_id,
        request["id"],
        source_revision="source-revision-1",
    )

    approved_manifest = published["manifest"]
    new_version = published["version"]
    approved_bytes = {
        item["image"]: storage.read_version_file(event_id, new_version, item["image"])
        for item in approved_manifest["gallery"]
    }
    public_payload = build_public_gallery_update(
        events_payload,
        event_id,
        approved_manifest,
        lambda relative: approved_bytes[relative],
        request_id="opaque-rehearsal-id",
        source_commit_sha="source-revision-1",
    )

    for relative, data in public_payload["files"].items():
        destination = site / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    events_path.write_text(
        json.dumps(public_payload["events"], indent=2) + "\n",
        encoding="utf-8",
    )

    env = {"SITE_BASE_URL": "https://divineriverchurch.org", "PATH": "/usr/bin:/bin"}
    first_build = subprocess.run(
        [sys.executable, "build.py"],
        cwd=site,
        env=env,
        text=True,
        capture_output=True,
    )
    assert first_build.returncode == 0, first_build.stdout + first_build.stderr
    events_html = (site / "dist" / "events" / "index.html").read_text(encoding="utf-8")
    for item in approved_manifest["gallery"]:
        public_path = next(
            path
            for path in public_payload["file_sha256"]
            if Path(path).name == Path(item["image"]).name
        )
        assert public_path.replace("src/", "", 1) in events_html
        built = site / "dist" / public_path.replace("src/", "", 1)
        assert built.is_file()
        assert hashlib.sha256(built.read_bytes()).hexdigest() == item["sha256"]

    built_poster = site / "dist" / poster_rel
    assert built_poster.read_bytes() == poster_bytes
    for old_path in old_gallery_bytes:
        assert old_path not in events_html
    assert "PRIVATE_MARKER" not in "".join(
        path.read_text(encoding="utf-8", errors="ignore")
        for path in (site / "dist").rglob("*")
        if path.is_file()
    )

    # Simulate a broken applied payload, then roll back from the verified version.
    events_path.write_text("{ broken", encoding="utf-8")
    failed_build = subprocess.run(
        [sys.executable, "build.py"],
        cwd=site,
        env=env,
        text=True,
        capture_output=True,
    )
    assert failed_build.returncode != 0

    rolled_back = service.rollback(
        "editor@example.invalid",
        "media_editor",
        event_id,
        expected_manifest_sha256=approved_manifest["manifest_sha256"] if "manifest_sha256" in approved_manifest else None,
        source_revision="source-revision-1",
    )
    restored_manifest = rolled_back["manifest"]
    for item in [{"image": restored_manifest["poster"]}] + restored_manifest["gallery"]:
        relative = item["image"]
        restored = storage.read_version_file(event_id, rolled_back["version"], relative)
        (site / "src" / relative).write_bytes(restored)
    events_path.write_bytes(original_events_bytes)

    restored_build = subprocess.run(
        [sys.executable, "build.py"],
        cwd=site,
        env=env,
        text=True,
        capture_output=True,
    )
    assert restored_build.returncode == 0, restored_build.stdout + restored_build.stderr
    restored_html = (site / "dist" / "events" / "index.html").read_text(encoding="utf-8")
    for relative, original in old_gallery_bytes.items():
        assert relative in restored_html
        assert (site / "dist" / relative).read_bytes() == original
    assert (site / "dist" / poster_rel).read_bytes() == poster_bytes
