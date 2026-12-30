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


class StrictGalleryTransport:
    def __init__(self, *, base_sha: str = "base-sha") -> None:
        self.requests = []
        self.base_sha = base_sha
        self.branches = {}
        self.branch_contents = {}
        self.branch_commits = {}
        self.base_files = {}
        self.pulls = []
        self.puts = []
        self.pull_payloads = []
        self.pull_create_failures = []
        self.fail_put_once = {}
        self.commit_counter = 0
        self.pr_counter = 0

    def set_base_file(self, path: str, data: bytes) -> None:
        self.base_files[path] = bytes(data)

    @staticmethod
    def _blob_sha(data: bytes) -> str:
        return "blob-" + hashlib.sha256(data).hexdigest()[:16]

    def add_commit(self, branch: str, message: str, files: dict[str, bytes]) -> str:
        self.commit_counter += 1
        sha = f"commit-{self.commit_counter}"
        self.branch_commits.setdefault(branch, []).append(
            {"sha": sha, "message": message, "files": sorted(files)}
        )
        for path, data in files.items():
            self.branch_contents.setdefault(branch, {})[path] = bytes(data)
        self.branches[branch] = sha
        return sha

    def _contents(self, path: str, data: bytes):
        return 200, {
            "type": "file",
            "sha": self._blob_sha(data),
            "encoding": "base64",
            "content": base64.b64encode(data).decode("ascii"),
        }

    def request(self, method, url, headers, payload=None):
        import urllib.parse

        self.requests.append((method, url, dict(headers), payload))
        parts = urllib.parse.urlsplit(url)
        path = parts.path
        query = urllib.parse.parse_qs(parts.query)
        if path.endswith("/access_tokens"):
            return 201, {"token": "installation-token"}
        prefix = "/repos/owner/repo"
        if not path.startswith(prefix):
            raise AssertionError(url)
        rel = path[len(prefix):]
        if method == "GET" and rel == "/git/ref/heads/main":
            return 200, {"object": {"sha": self.base_sha}}
        if rel.startswith("/git/ref/heads/"):
            branch = rel[len("/git/ref/heads/"):]
            if method == "GET":
                if branch in self.branches:
                    return 200, {"object": {"sha": self.branches[branch]}}
                return 404, {"message": "Not Found"}
            raise AssertionError(url)
        if method == "POST" and rel == "/git/refs":
            branch = payload["ref"][len("refs/heads/"):]
            if branch in self.branches:
                return 422, {"message": "Reference already exists"}
            self.branch_contents[branch] = {
                file_path: bytes(data) for file_path, data in self.base_files.items()
            }
            self.branch_commits[branch] = []
            self.branches[branch] = payload["sha"]
            return 201, {"ref": payload["ref"], "object": {"sha": payload["sha"]}}
        if method == "GET" and rel.startswith("/compare/"):
            compare = rel[len("/compare/"):]
            base_ref, branch_encoded = compare.split("...", 1)
            branch = urllib.parse.unquote(branch_encoded)
            if branch not in self.branches:
                return 404, {"message": "Not Found"}
            commits = self.branch_commits.get(branch, [])
            if self.branches[branch] == self.base_sha or not commits:
                return 200, {"status": "identical", "ahead_by": 0, "commits": [], "files": []}
            files = []
            for commit in commits:
                for filename in commit["files"]:
                    if filename not in files:
                        files.append(filename)
            return 200, {
                "status": "ahead",
                "ahead_by": len(commits),
                "commits": [
                    {"sha": commit["sha"], "commit": {"message": commit["message"]}}
                    for commit in commits
                ],
                "files": [{"filename": filename} for filename in files],
            }
        if "/contents/" in rel:
            raw_path = rel.split("/contents/", 1)[1]
            file_path = urllib.parse.unquote(raw_path)
            if method == "GET":
                ref = query.get("ref", [""])[0]
                if ref == "main" or ref == self.base_sha:
                    if file_path in self.base_files:
                        return self._contents(file_path, self.base_files[file_path])
                    return 404, {"message": "Not Found"}
                if ref in self.branches:
                    contents = self.branch_contents.get(ref, {})
                    if file_path in contents:
                        return self._contents(file_path, contents[file_path])
                    return 404, {"message": "Not Found"}
                return 404, {"message": "Not Found"}
            if method == "PUT":
                branch = payload["branch"]
                if branch not in self.branches:
                    return 404, {"message": "Not Found"}
                failures = self.fail_put_once.get(file_path)
                if failures:
                    status = failures.pop(0)
                    if status:
                        return status, {"message": "Injected write failure"}
                existing = self.branch_contents[branch].get(file_path)
                supplied_sha = payload.get("sha")
                if existing is not None:
                    if supplied_sha != self._blob_sha(existing):
                        return 409, {"message": "sha does not match existing blob"}
                elif supplied_sha:
                    return 422, {"message": "sha supplied for absent file"}
                try:
                    data = base64.b64decode(payload["content"])
                except Exception:
                    return 422, {"message": "invalid content"}
                self.branch_contents[branch][file_path] = data
                self.commit_counter += 1
                commit_sha = f"commit-{self.commit_counter}"
                self.branches[branch] = commit_sha
                self.branch_commits.setdefault(branch, []).append(
                    {
                        "sha": commit_sha,
                        "message": payload["message"],
                        "files": [file_path],
                    }
                )
                self.puts.append(
                    {
                        "path": file_path,
                        "branch": branch,
                        "sha": supplied_sha,
                        "data": data,
                    }
                )
                return 201, {
                    "content": {"sha": self._blob_sha(data)},
                    "commit": {"sha": commit_sha},
                }
            raise AssertionError(url)
        if rel == "/pulls":
            if method == "GET":
                head = query.get("head", [""])[0]
                branch = head.split(":", 1)[1] if ":" in head else head
                state = query.get("state", ["open"])[0]
                results = []
                for pull in self.pulls:
                    if pull["head"]["ref"] != branch:
                        continue
                    if state == "open" and pull["state"] != "open":
                        continue
                    results.append(pull)
                return 200, results
            if method == "POST":
                if self.pull_create_failures:
                    status = self.pull_create_failures.pop(0)
                    if status:
                        return status, {"message": "Injected pull failure"}
                self.pull_payloads.append(json.loads(json.dumps(payload)))
                self.pr_counter += 1
                pull = {
                    "number": self.pr_counter,
                    "html_url": f"https://github.com/owner/repo/pull/{self.pr_counter}",
                    "state": "open",
                    "draft": payload.get("draft") is True,
                    "merged": False,
                    "head": {"ref": payload["head"]},
                    "base": {"ref": payload["base"]},
                }
                self.pulls.append(pull)
                return 201, pull
            raise AssertionError(url)
        raise AssertionError(url)


def _adapter(transport, *, base_branch: str = "main") -> GitHubAppAdapter:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    return GitHubAppAdapter(
        app_id="1",
        installation_id="2",
        private_key=private_pem,
        repository="owner/repo",
        base_branch=base_branch,
        transport=transport,
    )


def _gallery_payload(
    *,
    request_id: str = "opaque123",
    source_commit_sha: str = "base-sha",
    event_id: str = "event-1",
    files: dict[str, bytes] | None = None,
) -> dict:
    return {
        "request_id": request_id,
        "event_id": event_id,
        "manifest_sha256": "manifest-hash",
        "source_commit_sha": source_commit_sha,
        "events": {"events": [{"id": event_id, "media": {"gallery": []}}]},
        "files": files
        if files is not None
        else {"src/assets/images/events/event-1/new.png": b"image-bytes"},
        "file_sha256": {},
    }


def test_task3_gallery_pr_payload_is_allow_listed_and_opaque():
    transport = StrictGalleryTransport(base_sha="base-sha")
    transport.set_base_file("src/data/events.json", b'{"events":[]}')
    adapter = _adapter(transport, base_branch="joels-branch")
    payload = _gallery_payload()

    result = adapter.create_gallery_pr(payload)

    assert result.branch == "approved-update/opaque123"
    assert result.pr_number == 1
    assert result.resumed is False
    assert result.file_sha256["src/data/events.json"] == _sha(
        transport.branch_contents["approved-update/opaque123"]["src/data/events.json"]
    )
    pull = transport.pull_payloads[-1]
    assert pull["base"] == "main"
    assert pull["head"] == "approved-update/opaque123"
    assert pull["draft"] is True
    assert "opaque123" in pull["title"]
    assert "manifest-hash" in pull["body"]
    committed = [item for item in transport.puts]
    assert any(item["data"].startswith(b"{") for item in committed)
    image_put = next(
        item for item in committed if item["path"].endswith("/new.png")
    )
    events_put = next(
        item for item in committed if item["path"] == "src/data/events.json"
    )
    assert image_put["sha"] is None
    assert events_put["sha"] == "blob-" + hashlib.sha256(b'{"events":[]}').hexdigest()[:16]
    assert all(
        "editor@" not in json.dumps(item, default=str)
        for item in committed
    )
    puts = [
        payload
        for method, url, headers, payload in transport.requests
        if method == "PUT" and "/contents/" in url
    ]
    assert len(puts) == 2
    assert all("editor@" not in json.dumps(item) for item in puts)


def test_task3_gallery_pr_rejects_foreign_branch_and_stale_source():
    transport = StrictGalleryTransport(base_sha="base-sha")
    transport.set_base_file("src/data/events.json", b'{"events":[]}')
    transport.branches["approved-update/opaque123"] = "foreign-commit"
    transport.branch_contents["approved-update/opaque123"] = {
        "src/data/events.json": b"foreign",
    }
    transport.branch_commits["approved-update/opaque123"] = [
        {"sha": "foreign-commit", "message": "Foreign change", "files": ["README.md"]}
    ]
    adapter = _adapter(transport)
    try:
        adapter.create_gallery_pr(_gallery_payload())
        raise AssertionError("foreign branch was accepted")
    except Exception as exc:
        assert getattr(exc, "code", None) == "publication_conflict"
        assert getattr(exc, "retryable", None) is False
    assert transport.pull_payloads == []

    stale_transport = StrictGalleryTransport(base_sha="moved-source")
    stale_transport.set_base_file("src/data/events.json", b'{"events":[]}')
    stale_adapter = _adapter(stale_transport)
    try:
        stale_adapter.create_gallery_pr(_gallery_payload())
        raise AssertionError("stale source was accepted")
    except Exception as exc:
        assert getattr(exc, "code", None) == "stale_source"
        assert getattr(exc, "retryable", None) is False
    assert stale_transport.branches == {}
    assert stale_transport.pull_payloads == []


def test_task3_gallery_pr_rejects_disallowed_path_and_blob_conflicts():
    transport = StrictGalleryTransport(base_sha="base-sha")
    transport.set_base_file("src/data/events.json", b'{"events":[]}')
    adapter = _adapter(transport)
    bad = _gallery_payload(files={"README.md": b"not allowed"})
    try:
        adapter.create_gallery_pr(bad)
        raise AssertionError("disallowed path was accepted")
    except Exception as exc:
        assert getattr(exc, "code", None) == "invalid_payload"
        assert getattr(exc, "retryable", None) is False
    assert transport.requests == []

    for status in (409, 422):
        conflict_transport = StrictGalleryTransport(base_sha="base-sha")
        conflict_transport.set_base_file("src/data/events.json", b'{"events":[]}')
        conflict_transport.fail_put_once["src/data/events.json"] = [status]
        conflict_adapter = _adapter(conflict_transport)
        try:
            conflict_adapter.create_gallery_pr(_gallery_payload())
            raise AssertionError("blob conflict was accepted")
        except Exception as exc:
            assert getattr(exc, "code", None) == "blob_sha_conflict"
            assert getattr(exc, "retryable", None) is False
        assert conflict_transport.pull_payloads == []


def test_task3_gallery_pr_resumes_partial_branch_without_duplicate_pr():
    transport = StrictGalleryTransport(base_sha="base-sha")
    transport.set_base_file("src/data/events.json", b'{"events":[]}')
    image_path = "src/assets/images/events/event-1/new.png"
    transport.fail_put_once["src/data/events.json"] = [500]
    adapter = _adapter(transport)
    try:
        adapter.create_gallery_pr(_gallery_payload())
        raise AssertionError("injected content failure was accepted")
    except Exception as exc:
        assert getattr(exc, "code", None) == "contents_write_failed"
        assert getattr(exc, "retryable", None) is True
    assert len([item for item in transport.puts if item["path"] == image_path]) == 1
    assert transport.pull_payloads == []

    resumed = adapter.create_gallery_pr(_gallery_payload())
    assert resumed.pr_number == 1
    assert resumed.resumed is True
    assert len([item for item in transport.puts if item["path"] == image_path]) == 1
    assert len(transport.pull_payloads) == 1
    assert transport.branch_contents["approved-update/opaque123"]["src/data/events.json"].startswith(b"{")

    again = adapter.create_gallery_pr(_gallery_payload())
    assert again.pr_number == resumed.pr_number
    assert again.resumed is True
    assert len(transport.pull_payloads) == 1
    assert len(transport.puts) == 2


def _jpeg() -> bytes:
    return b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x02\x00\x02\x01\x01\x11\x00\xff\xd9"


def _initialize_public_event(harness):
    import test_gallery_media as gm

    event_id = "his-touch-worship-experience-2026"
    events_path = PROJECT_ROOT / "src" / "data" / "events.json"
    events_payload = json.loads(events_path.read_text(encoding="utf-8"))
    event = next(item for item in events_payload["events"] if item["id"] == event_id)
    poster_path = event["media"]["poster"]
    harness["service"].initialize_event(
        event_id,
        poster_path=poster_path,
        poster_alt=event["media"].get("poster_alt", "Poster"),
        poster_data=_jpeg(),
        gallery=[
            {
                "path": f"assets/images/events/{event_id}/old-{index}.png",
                "alt": f"Old {index}",
                "layout": "portrait",
                "data": gm.png(2, 2, 10 + index),
            }
            for index in (1, 2)
        ],
        source_revision=gm.SOURCE_REVISION,
    )
    return event_id, events_path


def _publication_harness(tmp_path):
    import test_gallery_media as gm

    harness = gm.make_harness(
        tmp_path,
        max_file_bytes=5_000_000,
        max_total_bytes=50_000_000,
    )
    event_id, events_path = _initialize_public_event(harness)
    transport = StrictGalleryTransport(base_sha=gm.SOURCE_REVISION)
    transport.set_base_file("src/data/events.json", events_path.read_bytes())
    harness["transport"] = transport
    harness["event_id"] = event_id
    harness["api"].github = _adapter(transport, base_branch="joels-branch")
    return harness


def _create_approved_replacement(harness):
    import test_gallery_media as gm

    api = harness["api"]
    event_id = harness["event_id"]
    active_sha = harness["service"].current_manifest(event_id)["manifest_sha256"]
    editor_csrf = gm.session(api, gm.EDITOR)
    payload = {
        "event_id": event_id,
        "expected_manifest_sha256": active_sha,
        "expected_source_revision": gm.SOURCE_REVISION,
        "expected_image_count": 2,
        "images": [
            {
                "path": f"assets/images/events/{event_id}/new-{index}.png",
                "alt": f"New {index}",
                "layout": "portrait",
                "data_base64": base64.b64encode(gm.png(2, 2, 80 + index)).decode("ascii"),
            }
            for index in (1, 2)
        ],
    }
    created = gm.post(api, gm.EDITOR, editor_csrf, "/admin/gallery/replacements", payload)
    assert created.status == 201, created.body
    request_id = created.body["replacement"]["id"]
    approver_csrf = gm.session(api, gm.APPROVER)
    approved = gm.post(
        api,
        gm.APPROVER,
        approver_csrf,
        f"/admin/gallery/replacements/{request_id}/approve",
        {"event_id": event_id},
    )
    assert approved.status == 200, approved.body
    return request_id, editor_csrf, created.body["replacement"]


def test_task3_github_publish_is_pending_until_verified_and_gates_cleanup(tmp_path):
    import test_gallery_media as gm
    from admin_worker.gallery_media import GalleryError

    harness = _publication_harness(tmp_path)
    api = harness["api"]
    transport = harness["transport"]
    event_id = harness["event_id"]
    service = harness["service"]
    request_id, editor_csrf, request = _create_approved_replacement(harness)
    initial_active = service.current_manifest(event_id)

    published = gm.post(
        api,
        gm.EDITOR,
        editor_csrf,
        f"/admin/gallery/replacements/{request_id}/publish",
        {"event_id": event_id},
    )
    assert published.status == 200, published.body
    body = published.body
    assert body["publication_status"] == "pr_created"
    assert body["public_site_updated"] is False
    assert body["publication_pending"] is True
    assert body["request"]["status"] == "publication_pending"
    assert body["version"] == "v2"
    record = body["approved_public_update"]
    assert record["publication_status"] == "pr_created"
    assert record["pr_number"] == 1
    assert record["branch"] == f"approved-update/{request_id}"
    assert record["commit_sha"] in transport.branches.values()
    assert record["file_sha256"]["src/data/events.json"]
    assert "editor@" not in json.dumps(transport.pull_payloads[-1])
    assert "approver@" not in json.dumps(transport.pull_payloads[-1])
    state = harness["storage"].load_state(event_id)
    assert state["active_version"] == initial_active["version"] == "v1"
    assert state["pending_version"] == "v2"
    assert state["rollback_version"] is None
    assert service.current_manifest(event_id)["version"] == "v1"

    duplicate = gm.post(
        api,
        gm.EDITOR,
        editor_csrf,
        f"/admin/gallery/replacements/{request_id}/publish",
        {"event_id": event_id},
    )
    assert duplicate.status == 200, duplicate.body
    assert duplicate.body["publication_status"] == "pr_created"
    assert len(transport.pull_payloads) == 1
    assert len(transport.puts) == len([p for p in transport.puts if p["branch"] == f"approved-update/{request_id}"])

    read_back = api.handle(
        "GET",
        f"/admin/gallery/publications/{request_id}",
        gm.headers(gm.EDITOR),
    )
    assert read_back.status == 200, read_back.body
    assert read_back.body["publication_status"] == "pr_created"

    harness["clock"].advance(days=91)
    backup_id = request["backup_id"]
    blocked_preview = gm.post(
        api,
        gm.ADMIN,
        gm.session(api, gm.ADMIN),
        "/admin/gallery/cleanup/preview",
        {"event_id": event_id, "backup_id": backup_id},
    )
    assert blocked_preview.status == 409
    assert blocked_preview.body["error"]["code"] == "cleanup_blocked"
    blocked_request = gm.post(
        api,
        gm.ADMIN,
        gm.session(api, gm.ADMIN),
        "/admin/gallery/cleanup/requests",
        {"event_id": event_id, "backup_id": backup_id},
    )
    assert blocked_request.status == 409
    assert blocked_request.body["error"]["code"] == "cleanup_blocked"

    admin_csrf = gm.session(api, gm.ADMIN)
    editor_verify = gm.post(
        api,
        gm.EDITOR,
        editor_csrf,
        f"/admin/gallery/replacements/{request_id}/verify-publication",
        {"pr_merged": True, "deployment_verified": True, "ci_status": "passed", "commit_sha": record["commit_sha"]},
    )
    assert editor_verify.status == 403
    assert service.current_manifest(event_id)["version"] == "v1"

    wrong_commit = gm.post(
        api,
        gm.ADMIN,
        admin_csrf,
        f"/admin/gallery/replacements/{request_id}/verify-publication",
        {"pr_merged": True, "deployment_verified": True, "ci_status": "passed", "commit_sha": "wrong"},
    )
    assert wrong_commit.status == 409
    assert wrong_commit.body["error"]["code"] == "commit_mismatch"
    assert service.current_manifest(event_id)["version"] == "v1"

    intermediate = gm.post(
        api,
        gm.ADMIN,
        admin_csrf,
        f"/admin/gallery/replacements/{request_id}/verify-publication",
        {"pr_merged": True, "commit_sha": record["commit_sha"]},
    )
    assert intermediate.status == 200, intermediate.body
    assert intermediate.body["publication_status"] == "pr_merged"
    assert intermediate.body["activated"] is False
    assert service.current_manifest(event_id)["version"] == "v1"

    missing_ci = gm.post(
        api,
        gm.ADMIN,
        admin_csrf,
        f"/admin/gallery/replacements/{request_id}/verify-publication",
        {"pr_merged": True, "deployment_verified": True, "ci_status": "failed", "commit_sha": record["commit_sha"]},
    )
    assert missing_ci.status == 409
    assert missing_ci.body["error"]["code"] == "verification_failed"
    assert service.current_manifest(event_id)["version"] == "v1"

    verified = gm.post(
        api,
        gm.ADMIN,
        admin_csrf,
        f"/admin/gallery/replacements/{request_id}/verify-publication",
        {
            "event_id": event_id,
            "pr_merged": True,
            "deployment_verified": True,
            "ci_status": "passed",
            "commit_sha": record["commit_sha"],
        },
    )
    assert verified.status == 200, verified.body
    assert verified.body["publication_status"] == "deployment_verified"
    assert verified.body["activated"] is True
    assert verified.body["version"] == "v2"
    assert verified.body["rollback_version"] == "v1"
    assert verified.body["replacement"]["status"] == "published"
    active = service.current_manifest(event_id)
    assert active["version"] == "v2"
    assert active["rollback_version"] == "v1"
    assert active["manifest_sha256"] == body["manifest_sha256"]
    state = harness["storage"].load_state(event_id)
    assert "pending_version" not in state
    assert state["active_version"] == "v2"

    again = gm.post(
        api,
        gm.ADMIN,
        admin_csrf,
        f"/admin/gallery/replacements/{request_id}/verify-publication",
        {
            "pr_merged": True,
            "deployment_verified": True,
            "ci_status": "passed",
            "commit_sha": record["commit_sha"],
        },
    )
    assert again.status == 200, again.body
    assert again.body["already_verified"] is True
    assert len(transport.pull_payloads) == 1
    assert service.current_manifest(event_id)["version"] == "v2"

    preview_after = gm.post(
        api,
        gm.ADMIN,
        admin_csrf,
        "/admin/gallery/cleanup/preview",
        {"event_id": event_id, "backup_id": backup_id},
    )
    assert preview_after.status == 200, preview_after.body


def test_task3_github_publish_failure_retry_and_stale_are_recoverable(tmp_path):
    import test_gallery_media as gm

    harness = _publication_harness(tmp_path)
    api = harness["api"]
    transport = harness["transport"]
    event_id = harness["event_id"]
    service = harness["service"]
    request_id, editor_csrf, _ = _create_approved_replacement(harness)
    transport.pull_create_failures = [502]

    failed = gm.post(
        api,
        gm.EDITOR,
        editor_csrf,
        f"/admin/gallery/replacements/{request_id}/publish",
        {"event_id": event_id},
    )
    assert failed.status == 502
    assert service.current_manifest(event_id)["version"] == "v1"
    record = api.gallery_prs.get(request_id)
    assert record["publication_status"] == "failed"
    assert record["retryable"] is True
    assert record.get("pr_number") is None
    harness["clock"].advance(days=91)
    admin_csrf = gm.session(api, gm.ADMIN)
    editor_csrf = gm.session(api, gm.EDITOR)
    backup_id = harness["storage"].load_request(event_id, request_id)["backup_id"]
    blocked = gm.post(
        api,
        gm.ADMIN,
        admin_csrf,
        "/admin/gallery/cleanup/preview",
        {"event_id": event_id, "backup_id": backup_id},
    )
    assert blocked.status == 409
    assert blocked.body["error"]["code"] == "cleanup_blocked"

    retried = gm.post(
        api,
        gm.EDITOR,
        editor_csrf,
        f"/admin/gallery/replacements/{request_id}/publish",
        {"event_id": event_id},
    )
    assert retried.status == 200, retried.body
    assert retried.body["publication_status"] == "pr_created"
    assert retried.body["approved_public_update"]["pr_number"] == 1
    assert service.current_manifest(event_id)["version"] == "v1"
    assert len(transport.pulls) == 1
    assert len(transport.pull_payloads) == 1


def test_task3_github_publish_resumes_partial_writes_and_handles_blob_conflict(tmp_path):
    import test_gallery_media as gm

    harness = _publication_harness(tmp_path)
    api = harness["api"]
    transport = harness["transport"]
    event_id = harness["event_id"]
    service = harness["service"]
    request_id, editor_csrf, _ = _create_approved_replacement(harness)
    image_path = f"src/assets/images/events/{event_id}/new-1.png"
    events_rel = "src/data/events.json"
    transport.fail_put_once[events_rel] = [500]

    partial = gm.post(
        api,
        gm.EDITOR,
        editor_csrf,
        f"/admin/gallery/replacements/{request_id}/publish",
        {"event_id": event_id},
    )
    assert partial.status == 502
    assert service.current_manifest(event_id)["version"] == "v1"
    assert len([item for item in transport.puts if item["path"] == image_path]) == 1
    assert transport.pull_payloads == []
    record = api.gallery_prs.get(request_id)
    assert record["publication_status"] == "failed"
    assert record["retryable"] is True

    resumed = gm.post(
        api,
        gm.EDITOR,
        editor_csrf,
        f"/admin/gallery/replacements/{request_id}/publish",
        {"event_id": event_id},
    )
    assert resumed.status == 200, resumed.body
    assert resumed.body["publication_status"] == "pr_created"
    assert resumed.body["approved_public_update"]["resumed"] is True
    assert len([item for item in transport.puts if item["path"] == image_path]) == 1
    assert len(transport.pull_payloads) == 1
    assert service.current_manifest(event_id)["version"] == "v1"

    conflict_harness = _publication_harness(tmp_path / "conflict")
    conflict_api = conflict_harness["api"]
    conflict_transport = conflict_harness["transport"]
    conflict_event = conflict_harness["event_id"]
    conflict_service = conflict_harness["service"]
    conflict_id, conflict_csrf, _ = _create_approved_replacement(conflict_harness)
    conflict_transport.fail_put_once["src/data/events.json"] = [409]
    conflict = gm.post(
        conflict_api,
        gm.EDITOR,
        conflict_csrf,
        f"/admin/gallery/replacements/{conflict_id}/publish",
        {"event_id": conflict_event},
    )
    assert conflict.status == 409
    assert conflict.body["error"]["code"] == "blob_sha_conflict"
    assert conflict_service.current_manifest(conflict_event)["version"] == "v1"
    conflict_record = conflict_api.gallery_prs.get(conflict_id)
    assert conflict_record["publication_status"] == "failed"
    assert conflict_record["retryable"] is False
    assert conflict_transport.pull_payloads == []
    retried = gm.post(
        conflict_api,
        gm.EDITOR,
        conflict_csrf,
        f"/admin/gallery/replacements/{conflict_id}/publish",
        {"event_id": conflict_event},
    )
    assert retried.status == 409
    assert retried.body["error"]["code"] == "blob_sha_conflict"
    before_pull_attempts = len(
        [r for r in conflict_transport.requests if r[0] == "POST" and r[1].endswith("/pulls")]
    )
    assert before_pull_attempts == 0
    assert conflict_transport.pull_payloads == []


def test_task3_github_publish_stale_source_blocks_cleanup(tmp_path):
    import test_gallery_media as gm

    harness = _publication_harness(tmp_path)
    api = harness["api"]
    transport = harness["transport"]
    event_id = harness["event_id"]
    service = harness["service"]
    request_id, editor_csrf, request = _create_approved_replacement(harness)
    transport.base_sha = "moved-source"
    stale = gm.post(
        api,
        gm.EDITOR,
        editor_csrf,
        f"/admin/gallery/replacements/{request_id}/publish",
        {"event_id": event_id},
    )
    assert stale.status == 409
    assert stale.body["error"]["code"] == "revision_conflict"
    record = api.gallery_prs.get(request_id)
    assert record["publication_status"] == "stale"
    assert record["retryable"] is False
    assert service.current_manifest(event_id)["version"] == "v1"
    assert transport.branches == {}
    assert transport.pull_payloads == []
    harness["clock"].advance(days=91)
    preview = gm.post(
        api,
        gm.ADMIN,
        gm.session(api, gm.ADMIN),
        "/admin/gallery/cleanup/preview",
        {"event_id": event_id, "backup_id": request["backup_id"]},
    )
    assert preview.status == 409
    assert preview.body["error"]["code"] == "cleanup_blocked"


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


def _canonical_draft(target_type: str, target_id: str, details: dict, *, draft_id: str = "canon1", title: str = "Approved canonical change") -> dict:
    from admin_worker.github_app import public_payload_sha256

    draft = {
        "id": draft_id,
        "target_type": target_type,
        "target_id": target_id,
        target_type + "_id": target_id,
        "event_id": target_id,
        "title": title,
        "change_type": "content",
        "details": details,
        "video_links": [],
        "media_requests": [],
        "created_by": "editor@example.test",
        "approved_by": "approver@example.test",
        "approval_status": "approved",
        "approved_revision": 2,
        "revision": 2,
        "source_revision": "base-sha",
    }
    draft["approved_content_sha256"] = public_payload_sha256(draft)
    return draft


def test_Correction4_canonical_adapter_updates_event_programme_and_recording_against_main():
    events_raw = (PROJECT_ROOT / "src/data/events.json").read_bytes()
    programmes_raw = (PROJECT_ROOT / "src/data/programmes.json").read_bytes()
    videos_raw = (PROJECT_ROOT / "src/data/event_videos.json").read_bytes()
    events = json.loads(events_raw)
    programmes = json.loads(programmes_raw)
    event_id = events["events"][0]["id"]
    programme_id = programmes["programmes"][0]["id"]

    transport = StrictGalleryTransport(base_sha="base-sha")
    for path, data in {
        "src/data/events.json": events_raw,
        "src/data/programmes.json": programmes_raw,
        "src/data/event_videos.json": videos_raw,
    }.items():
        transport.set_base_file(path, data)
    adapter = _adapter(transport, base_branch="joels-branch")

    event_result = adapter.create_draft_pr(
        _canonical_draft(
            "event",
            event_id,
            {"summary": "Canonical updated event summary", "venue": "Main Sanctuary"},
            draft_id="canonevent1",
        )
    )
    assert event_result.pr_number == 1
    assert transport.pull_payloads[-1]["base"] == "main"
    assert transport.pull_payloads[-1]["draft"] is True
    branch = event_result.branch
    updated_events = json.loads(transport.branch_contents[branch]["src/data/events.json"])
    assert updated_events["events"][0]["summary"] == "Canonical updated event summary"
    assert updated_events["events"][0]["venue"] == "Main Sanctuary"
    assert json.loads(transport.branch_contents[branch]["src/data/programmes.json"]) == programmes

    programme_result = adapter.create_draft_pr(
        _canonical_draft(
            "programme",
            programme_id,
            {"name": "Canonical programme name", "description": "Updated programme description"},
            draft_id="canonprog1",
            title="Canonical programme name",
        )
    )
    updated_programmes = json.loads(transport.branch_contents[programme_result.branch]["src/data/programmes.json"])
    assert updated_programmes["programmes"][0]["name"] == "Canonical programme name"
    assert updated_programmes["programmes"][0]["description"] == "Updated programme description"

    recording_result = adapter.create_draft_pr(
        _canonical_draft(
            "recording",
            event_id,
            {"title": "Sunday evening recording", "url": "https://youtu.be/dQw4w9WgXcQ"},
            draft_id="canonrec1",
            title="Sunday evening recording",
        )
    )
    updated_videos = json.loads(transport.branch_contents[recording_result.branch]["src/data/event_videos.json"])
    assert updated_videos["videos"][0]["event_id"] == event_id
    assert updated_videos["videos"][0]["url"] == "https://youtu.be/dQw4w9WgXcQ"
    assert updated_videos["videos"][0]["title"] == "Sunday evening recording"


def test_Correction4_canonical_adapter_resumes_and_reuses_existing_draft_pr():
    events_raw = (PROJECT_ROOT / "src/data/events.json").read_bytes()
    transport = StrictGalleryTransport(base_sha="base-sha")
    transport.set_base_file("src/data/events.json", events_raw)
    transport.set_base_file("src/data/programmes.json", (PROJECT_ROOT / "src/data/programmes.json").read_bytes())
    transport.set_base_file("src/data/event_videos.json", (PROJECT_ROOT / "src/data/event_videos.json").read_bytes())
    adapter = _adapter(transport)
    event_id = json.loads(events_raw)["events"][0]["id"]
    draft = _canonical_draft("event", event_id, {"summary": "Resume summary"}, draft_id="canonresume1")

    first = adapter.create_draft_pr(draft)
    again = adapter.create_draft_pr(draft)
    assert again.pr_number == first.pr_number
    assert again.resumed is True
    assert len(transport.pull_payloads) == 1
    assert len([item for item in transport.puts if item["path"] == "src/data/events.json"]) == 1
