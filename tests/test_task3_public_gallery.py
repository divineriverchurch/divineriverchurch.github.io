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
