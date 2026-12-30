"""pytest tests for Stage 5 - access-protected admin MVP (AT20-AT22, REG05)."""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import sys
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build
from admin_worker.app import AdminAPI, ConflictError
from admin_worker.audit import AuditLog
from admin_worker.auth import (
    AdminConfig,
    MockAuthForbidden,
    StaticJwksProvider,
)
from admin_worker.github_app import GitHubAppAdapter, GitHubAppError, public_payload_sha256
from admin_worker.idempotency import idempotency_payload_hash
from admin_worker.store import DraftStore

ISSUER = "https://divine-river-test.cloudflareaccess.com"
AUDIENCE = "divine-river-admin-test"
KEY_ID = "stage5-test-key"
FIXED_NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
ROLE_MAP = {
    "editor@example.test": "media_editor",
    "approver@example.test": "content_approver",
    "admin@example.test": "administrator",
    "second-admin@example.test": "administrator",
    "developer@example.test": "developer",
    "automation@example.test": "automation",
}
CSRF_SECRET = "test-csrf-secret-0123456789abcdef"
SOURCE_REVISION = "stage5-source-revision"


def _key_pair():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(public_key))
    jwk.update({"kid": KEY_ID, "alg": "RS256", "use": "sig"})
    return private_key, private_pem, jwk


PRIVATE_KEY, PRIVATE_PEM, PUBLIC_JWK = _key_pair()
OTHER_PRIVATE_KEY, _, _ = _key_pair()
JWKS_PROVIDER = StaticJwksProvider({KEY_ID: PUBLIC_JWK})


def token(
    email: str = "editor@example.test",
    *,
    issuer: str = ISSUER,
    audience: str = AUDIENCE,
    expires_in: int = 300,
    key=PRIVATE_KEY,
    algorithm: str = "RS256",
    kid: str = KEY_ID,
    jti: str = "test-session",
) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "iss": issuer,
        "aud": audience,
        "sub": f"user:{email}",
        "email": email,
        "iat": int((now - timedelta(seconds=30)).timestamp()),
        "exp": int((now + timedelta(seconds=expires_in)).timestamp()),
        "jti": jti,
    }
    return jwt.encode(claims, key, algorithm=algorithm, headers={"kid": kid})


def config(**overrides) -> AdminConfig:
    values = {
        "environment": "local",
        "auth_mode": "cloudflare",
        "access_issuer": ISSUER,
        "access_audience": AUDIENCE,
        "jwks_provider": JWKS_PROVIDER,
        "role_map": ROLE_MAP,
        "csrf_secret": CSRF_SECRET,
        "source_revision": SOURCE_REVISION,
        "repository": "divine-river/test-site",
        "base_branch": "joels-branch",
        "github_app_id": "12345",
        "github_installation_id": "67890",
        "github_private_key": PRIVATE_PEM,
        "clock": lambda: FIXED_NOW,
    }
    values.update(overrides)
    return AdminConfig(**values)


class FakeGitHub:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[dict] = []
        self.fail = fail

    def create_draft_pr(self, draft):
        self.calls.append(dict(draft))
        if self.fail:
            from admin_worker.github_app import GitHubAppError

            raise GitHubAppError("simulated failure")
        from admin_worker.github_app import GitHubPR

        draft_id = draft["id"]
        return GitHubPR(
            branch=f"approved-update/{draft_id}",
            commit_sha="c0ffee1234567890",
            pr_number=42,
            pr_url=f"https://github.com/divine-river/test-site/pull/42",
        )


def make_api(cfg=None, *, github=None, audit=None, environ=None):
    cfg = cfg or config()
    return AdminAPI(
        cfg,
        github=github if github is not None else FakeGitHub(),
        audit=audit if audit is not None else AuditLog(cfg.audit_path, cfg.clock),
        environ={} if environ is None else environ,
    )


def cf_headers(value: str) -> dict[str, str]:
    return {"Cf-Access-Jwt-Assertion": value}


def body_bytes(value) -> bytes:
    return json.dumps(value).encode("utf-8")


def session(api, email="editor@example.test", **token_kwargs) -> str:
    response = api.handle(
        "POST",
        "/admin/session",
        cf_headers(token(email, **token_kwargs)),
    )
    assert response.status == 200, response.body
    return response.body["csrf_token"]


def submit(api, csrf, email="editor@example.test", **overrides):
    payload = {
        "event_id": "his-touch-worship-experience-2026",
        "title": "Stage 5 admin draft",
        "details": {"summary": "Draft body"},
        "video_links": ["https://youtu.be/dQw4w9WgXcQ"],
        "media_requests": [{"path": "uploads/stage5/poster.jpg", "alt": "Poster"}],
    }
    payload.update(overrides)
    return api.handle(
        "POST",
        "/admin/drafts",
        {**cf_headers(token(email)), "X-CSRF-Token": csrf},
        body_bytes(payload),
    )


def test_AT20_unauthorised_requests_have_no_side_effects():
    github = FakeGitHub()
    api = make_api(github=github)

    responses = [
        api.handle("GET", "/admin/drafts", {}),
        api.handle("GET", "/admin/drafts", cf_headers(token("denied@example.test"))),
        api.handle("GET", "/admin/drafts", cf_headers(token(expires_in=-120))),
        api.handle("GET", "/admin/drafts", cf_headers(token(audience="wrong-audience"))),
        api.handle(
            "GET",
            "/admin/drafts",
            {
                "X-Admin-Email": "admin@example.test",
                "X-Admin-Role": "administrator",
            },
        ),
        api.handle(
            "GET",
            "/admin/drafts",
            cf_headers(token(algorithm="HS256", key="attacker-secret-0123456789abcdef")),
        ),
        api.handle(
            "GET",
            "/admin/drafts",
            cf_headers(token(key=OTHER_PRIVATE_KEY)),
        ),
        api.handle(
            "GET",
            "/admin/drafts",
            cf_headers(token(issuer="https://attacker.example")),
        ),
    ]

    assert [response.status for response in responses] == [401, 403, 401, 401, 401, 401, 401, 401]
    assert github.calls == []
    assert api.drafts.count() == 0
    assert api.audit.entries == ()


def test_AT20_forged_csrf_and_origin_are_rejected_before_writes():
    cfg = config(allowed_origin="https://admin.example.test")
    github = FakeGitHub()
    api = make_api(cfg, github=github)
    csrf = session(api)

    missing_csrf = api.handle(
        "POST",
        "/admin/drafts",
        cf_headers(token()),
        body_bytes({"event_id": "his-touch-worship-experience-2026", "title": "x"}),
    )
    bad_csrf = api.handle(
        "POST",
        "/admin/drafts",
        {**cf_headers(token()), "X-CSRF-Token": "forged"},
        body_bytes({"event_id": "his-touch-worship-experience-2026", "title": "x"}),
    )
    bad_origin = api.handle(
        "POST",
        "/admin/drafts",
        {
            **cf_headers(token()),
            "X-CSRF-Token": csrf,
            "Origin": "https://attacker.example",
        },
        body_bytes({"event_id": "his-touch-worship-experience-2026", "title": "x"}),
    )

    assert missing_csrf.status == 403
    assert bad_csrf.status == 403
    assert bad_origin.status == 403
    assert github.calls == []
    assert api.drafts.count() == 0
    assert api.audit.entries == ()


def test_AT20_mock_auth_is_impossible_in_production_or_cloudflare_preview():
    mock_config = config(auth_mode="mock")

    with pytest.raises(MockAuthForbidden):
        make_api(mock_config, environ={})

    with pytest.raises(MockAuthForbidden):
        make_api(mock_config, environ={"ADMIN_ENV": "production"})

    with pytest.raises(MockAuthForbidden):
        make_api(replace(mock_config, environment="production"), environ={"ADMIN_ENV": "local"})

    with pytest.raises(MockAuthForbidden):
        make_api(mock_config, environ={"ADMIN_ENV": "local", "CF_PAGES": "1"})

    with pytest.raises(MockAuthForbidden):
        make_api(mock_config, environ={"ADMIN_ENV": "preview"})

    local = make_api(mock_config, environ={"ADMIN_ENV": "local"})
    response = local.handle("POST", "/admin/session", {"X-Mock-Email": "editor@example.test"})
    assert response.status == 200

    unknown = local.handle("POST", "/admin/session", {"X-Mock-Email": "nobody@example.test"})
    assert unknown.status == 403


def test_AT21_role_separation_and_server_derived_approval_metadata():
    github = FakeGitHub()
    audit = AuditLog(clock=lambda: FIXED_NOW)
    api = make_api(github=github, audit=audit)
    editor_csrf = session(api, "editor@example.test")

    denied_approval = api.handle(
        "POST",
        "/admin/approve",
        {**cf_headers(token("editor@example.test")), "X-CSRF-Token": editor_csrf},
        body_bytes({"draft_id": "missing"}),
    )
    assert denied_approval.status == 403

    submitted = submit(
        api,
        editor_csrf,
        approved_by="editor@example.test",
        approval_status="approved",
        approved_at="1999-01-01T00:00:00Z",
        created_at="1999-01-01T00:00:00Z",
        source_revision="client-supplied-revision",
        status="approved",
    )
    assert submitted.status == 201, submitted.body
    draft = submitted.body["draft"]
    assert draft["approved_by"] is None
    assert draft["approval_status"] == "pending"
    assert draft["created_at"] == "2026-12-15T12:00:00Z"
    assert draft["source_revision"] == SOURCE_REVISION
    assert draft["status"] == "draft"
    assert draft["created_by"] == "editor@example.test"

    cleanup = api.handle(
        "POST",
        "/admin/cleanup",
        {**cf_headers(token("editor@example.test")), "X-CSRF-Token": editor_csrf},
        body_bytes({"draft_id": draft["id"]}),
    )
    cleanup_approval = api.handle(
        "POST",
        f"/admin/cleanup/{draft['id']}/approve",
        {**cf_headers(token("editor@example.test")), "X-CSRF-Token": editor_csrf},
        body_bytes({}),
    )
    code_change = submit(api, editor_csrf, change_type="code", title="Change Python build")

    assert cleanup.status == 403
    assert cleanup_approval.status == 403
    assert code_change.status == 403
    assert len(github.calls) == 0
    assert api.drafts.count() == 1
    assert [entry.action for entry in audit.entries] == ["draft_submitted"]
    assert audit.entries[0].actor == "editor@example.test"
    assert audit.entries[0].role == "media_editor"
    assert audit.entries[0].commit_sha is None

    forged_role = api.handle(
        "POST",
        "/admin/approve",
        {
            **cf_headers(token("editor@example.test")),
            "X-Admin-Email": "approver@example.test",
            "X-Admin-Role": "administrator",
            "X-CSRF-Token": editor_csrf,
        },
        body_bytes({"draft_id": draft["id"]}),
    )
    assert forged_role.status == 403


def test_AT22_editor_to_approver_flow_creates_draft_pr_and_audit_trail():
    github = FakeGitHub()
    audit = AuditLog(clock=lambda: FIXED_NOW)
    api = make_api(github=github, audit=audit)
    editor_csrf = session(api, "editor@example.test")

    submitted = submit(api, editor_csrf, title="Easter 2027 draft")
    assert submitted.status == 201, submitted.body
    draft = submitted.body["draft"]
    draft_id = draft["id"]

    preview = api.handle(
        "POST",
        "/admin/preview",
        {**cf_headers(token("editor@example.test")), "X-CSRF-Token": editor_csrf},
        body_bytes({"draft_id": draft_id}),
    )
    assert preview.status == 202
    assert preview.body["draft"]["status"] == "preview_requested"

    self_approval = api.handle(
        "POST",
        "/admin/approve",
        {**cf_headers(token("editor@example.test")), "X-CSRF-Token": editor_csrf},
        body_bytes({"draft_id": draft_id}),
    )
    assert self_approval.status == 403

    approver_csrf = session(api, "approver@example.test")
    approval = api.handle(
        "POST",
        "/admin/approve",
        {**cf_headers(token("approver@example.test")), "X-CSRF-Token": approver_csrf},
        body_bytes({"draft_id": draft_id}),
    )
    assert approval.status == 200, approval.body
    approved = approval.body["draft"]
    assert approved["status"] == "approved"
    assert approved["approval_status"] == "approved"
    assert approved["approved_by"] == "approver@example.test"
    assert approved["approved_at"] == "2026-12-15T12:00:00Z"

    assert len(github.calls) == 1
    call = github.calls[0]
    assert call["created_by"] == "editor@example.test"
    assert call["source_revision"] == SOURCE_REVISION
    assert approved["branch"] == f"approved-update/{draft_id}"
    assert approved["pr_number"] == 42
    assert approved["commit_sha"] == "c0ffee1234567890"

    actions = [entry.action for entry in audit.entries]
    assert actions == ["draft_submitted", "preview_requested", "content_approved"]
    assert [entry.actor for entry in audit.entries] == [
        "editor@example.test",
        "editor@example.test",
        "approver@example.test",
    ]
    assert [entry.role for entry in audit.entries] == [
        "media_editor",
        "media_editor",
        "content_approver",
    ]
    assert all(entry.source_revision == SOURCE_REVISION for entry in audit.entries)
    assert all(entry.utc_timestamp == "2026-12-15T12:00:00Z" for entry in audit.entries)
    assert [entry.commit_sha for entry in audit.entries] == [None, None, "c0ffee1234567890"]
    assert audit.verify() is True


def test_AT22_cleanup_requires_an_independent_administrator():
    api = make_api()
    admin_csrf = session(api, "admin@example.test")
    draft = submit(api, session(api, "editor@example.test")).body["draft"]

    requested = api.handle(
        "POST",
        "/admin/cleanup",
        {**cf_headers(token("admin@example.test")), "X-CSRF-Token": admin_csrf},
        body_bytes({"draft_id": draft["id"], "reason": "superseded"}),
    )
    assert requested.status == 202, requested.body
    request_id = requested.body["cleanup"]["id"]

    self_approval = api.handle(
        "POST",
        f"/admin/cleanup/{request_id}/approve",
        {**cf_headers(token("admin@example.test")), "X-CSRF-Token": admin_csrf},
        body_bytes({}),
    )
    assert self_approval.status == 403

    second_csrf = session(api, "second-admin@example.test")
    approval = api.handle(
        "POST",
        f"/admin/cleanup/{request_id}/approve",
        {**cf_headers(token("second-admin@example.test")), "X-CSRF-Token": second_csrf},
        body_bytes({}),
    )
    assert approval.status == 200, approval.body
    assert approval.body["cleanup"]["approved_by"] == "second-admin@example.test"


def test_AT22_github_app_adapter_creates_authenticated_draft_pr():
    class FakeTransport:
        def __init__(self):
            self.requests = []

        def request(self, method, url, headers, payload=None):
            self.requests.append((method, url, dict(headers), payload))
            if url.endswith("/access_tokens"):
                return 201, {"token": "installation-token"}
            if "/git/ref/heads/" in url:
                return 200, {"object": {"sha": "base-sha"}}
            if url.endswith("/git/refs"):
                return 201, {"ref": "refs/heads/admin/test"}
            if "/contents/" in url:
                return 201, {"commit": {"sha": "commit-sha"}}
            if url.endswith("/pulls"):
                return 201, {"number": 7, "html_url": "https://github.com/divine-river/test-site/pull/7"}
            raise AssertionError(url)

    transport = FakeTransport()
    adapter = GitHubAppAdapter(
        app_id="12345",
        installation_id="67890",
        private_key=PRIVATE_PEM,
        repository="divine-river/test-site",
        base_branch="joels-branch",
        transport=transport,
    )
    draft = {
        "id": "draft123",
        "event_id": "his-touch-worship-experience-2026",
        "title": "Draft title",
        "created_by": "editor@example.test",
        "source_revision": SOURCE_REVISION,
        "revision": 1,
        "approval_status": "approved",
        "approved_by": "approver@example.test",
        "approved_revision": 1,
    }
    draft["approved_content_sha256"] = public_payload_sha256(draft)
    result = adapter.create_draft_pr(draft)

    assert result.branch == "approved-update/draft123"
    assert result.commit_sha == "commit-sha"
    assert result.pr_number == 7
    assert transport.requests[0][0] == "POST"
    assert transport.requests[0][1].endswith("/app/installations/67890/access_tokens")
    app_jwt = transport.requests[0][2]["Authorization"].removeprefix("Bearer ")
    assert jwt.decode(app_jwt, options={"verify_signature": False})["iss"] == "12345"
    pull = transport.requests[-1][3]
    assert pull["draft"] is True
    assert pull["head"] == "approved-update/draft123"
    assert pull["base"] == "joels-branch"
    encoded_draft = transport.requests[-2][3]["content"]
    decoded_draft = json.loads(base64.b64decode(encoded_draft))
    assert decoded_draft["title"] == "Draft title"
    assert "created_by" not in decoded_draft
    assert "editor@example.test" not in json.dumps(decoded_draft)
    assert "editor@example.test" not in transport.requests[-1][3]["body"]


def test_WP5_github_adapter_allows_main_only_for_approved_public_pr():
    class RecordingTransport:
        def __init__(self):
            self.requests = []

        def request(self, method, url, headers, payload=None):
            self.requests.append((method, url, dict(headers), payload))
            if url.endswith("/access_tokens"):
                return 201, {"token": "installation-token"}
            if "/git/ref/heads/" in url:
                return 200, {"object": {"sha": "base-sha"}}
            if url.endswith("/git/refs"):
                return 201, {"ref": "refs/heads/approved-update/test"}
            if "/contents/" in url:
                return 201, {"commit": {"sha": "commit-sha"}}
            if url.endswith("/pulls"):
                return 201, {
                    "number": 8,
                    "html_url": "https://github.com/divine-river/test-site/pull/8",
                }
            raise AssertionError(url)

    transport = RecordingTransport()
    adapter = GitHubAppAdapter(
        app_id="12345",
        installation_id="67890",
        private_key=PRIVATE_PEM,
        repository="divine-river/test-site",
        base_branch="main",
        transport=transport,
    )
    unapproved = {
        "id": "draft456",
        "event_id": "his-touch-worship-experience-2026",
        "title": "Unapproved",
        "created_by": "editor@example.test",
    }
    with pytest.raises(GitHubAppError):
        adapter.create_draft_pr(unapproved)

    approved = {
        "id": "draft456",
        "event_id": "his-touch-worship-experience-2026",
        "title": "Contact editor@example.test",
        "details": {
            "owner": "Admin@Example.Test",
            "private_notes": "PRIVATE_NOTE_APPROVAL_7Q",
        },
        "created_by": "editor@example.test",
        "created_by_role": "media_editor",
        "approved_by": "approver@example.test",
        "approval_status": "approved",
        "approved_revision": 2,
        "revision": 2,
        "source_revision": SOURCE_REVISION,
    }
    approved["approved_content_sha256"] = public_payload_sha256(approved)
    result = adapter.create_draft_pr(approved)

    assert result.branch == "approved-update/draft456"
    assert transport.requests[1][1].endswith("/git/ref/heads/main")
    encoded = transport.requests[-2][3]["content"]
    committed = base64.b64decode(encoded).decode("utf-8")
    assert "editor@example.test" not in committed.lower()
    assert "approver@example.test" not in committed.lower()
    assert "PRIVATE_NOTE_APPROVAL_7Q" not in committed
    assert "created_by" not in committed
    assert "approved_by" not in committed
    assert all(
        "admin-drafts/" not in request[1]
        for request in transport.requests
    )
    pull = transport.requests[-1][3]
    assert pull["base"] == "main"
    assert pull["head"] == "approved-update/draft456"
    assert pull["draft"] is True
    assert "@example.test" not in pull["title"].lower()
    assert "@example.test" not in pull["body"].lower()


def test_REG05_public_build_excludes_admin_secrets_and_private_drafts(tmp_path):
    marker = "SECRET-DRAFT-MARKER-REG05"
    api = make_api()
    csrf = session(api)
    submitted = submit(api, csrf, title=marker, details={"private": marker})
    assert submitted.status == 201

    os.environ["SITE_BASE_URL"] = "http://localhost:8000"
    build.build()

    forbidden = (
        marker,
        "editor@example.test",
        "approver@example.test",
        "ADMIN_ROLE_MAP",
        "ADMIN_CSRF_SECRET",
        "GITHUB_APP_PRIVATE_KEY",
        CSRF_SECRET,
        "Cf-Access-Jwt-Assertion",
        "BEGIN PRIVATE KEY",
        "BEGIN RSA PRIVATE KEY",
        "admin_worker",
        "draft_submitted",
    )
    for path in build.DIST_DIR.rglob("*"):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for value in forbidden:
            assert value not in text, f"{value!r} leaked into {path}"

    assert not (build.DIST_DIR / "admin").exists()
    assert api.drafts.get(submitted.body["draft"]["id"])["title"] == marker
    assert tmp_path.exists()


def test_Task4_staff_ui_is_accessible_and_role_scoped():
    api = make_api()
    response = api.handle(
        "GET", "/admin", cf_headers(token("editor@example.test"))
    )
    assert response.status == 200
    html = response.body["html"]
    assert '<meta name="viewport"' in html
    assert 'name="csrf_token"' in html
    assert '<label for="event-id">' in html
    assert '<label for="programme-id">' in html
    assert '<label for="gallery-files">' in html
    assert "@media (max-width: 1023px)" in html
    assert "Cleanup status" not in html
    assert response.headers["Cache-Control"] == "no-store, private"

    admin_api = make_api()
    admin_html = admin_api.handle(
        "GET", "/admin", cf_headers(token("admin@example.test"))
    ).body["html"]
    assert "Cleanup status" in admin_html


def test_Task4_private_draft_read_isolation():
    cfg = config(role_map={**ROLE_MAP, "editor2@example.test": "media_editor"})
    api = make_api(cfg)
    draft_id = submit(api, session(api, "editor@example.test")).body["draft"]["id"]

    other_editor = api.handle(
        "GET",
        f"/admin/drafts/{draft_id}",
        cf_headers(token("editor2@example.test")),
    )
    assert other_editor.status == 403
    approver = api.handle(
        "GET",
        f"/admin/drafts/{draft_id}",
        cf_headers(token("approver@example.test")),
    )
    assert approver.status == 200
    assert "Protected preview" in approver.body["html"]
    unauthenticated = api.handle("GET", f"/admin/drafts/{draft_id}", {})
    assert unauthenticated.status == 401


def test_Task4_sqlite_state_survives_restart(tmp_path):
    cfg = config(
        database_path=str(tmp_path / "admin.sqlite3"),
        audit_path=str(tmp_path / "audit.jsonl"),
    )
    api = make_api(cfg)
    draft_id = submit(api, session(api, "editor@example.test")).body["draft"]["id"]
    preview = api.handle(
        "POST",
        "/admin/preview",
        {**cf_headers(token("editor@example.test")), "X-CSRF-Token": session(api, "editor@example.test")},
        body_bytes({"draft_id": draft_id}),
    )
    assert preview.status == 202
    assert api.audit.verify() is True

    restarted = make_api(cfg)
    draft = restarted.drafts.get(draft_id)
    assert draft is not None
    assert draft["status"] == "preview_requested"
    assert restarted.audit.verify() is True
    assert len(restarted.audit.entries) == 2


def test_Task4_sqlite_conflict_and_idempotency(tmp_path):
    store = DraftStore(tmp_path / "admin.sqlite3")
    draft = store.create(
        {
            "id": "concurrent",
            "created_by": "editor@example.test",
            "status": "draft",
            "revision": 1,
            "created_at": "2026-12-23T00:00:00Z",
        }
    )
    revision = draft["revision"]
    store.update("concurrent", {"title": "first"}, expected_revision=revision)
    with pytest.raises(Exception) as conflict:
        store.update("concurrent", {"title": "second"}, expected_revision=revision)
    assert "changed since" in str(conflict.value)
    assert store.get("concurrent")["title"] == "first"

    api = make_api()
    csrf = session(api, "editor@example.test")
    first = submit(api, csrf, request_id="idem-1")
    second = submit(api, csrf, request_id="idem-1")
    assert first.status == 201
    assert second.status == 200
    assert second.body["idempotent"] is True
    assert api.drafts.count() == 1


def test_Task5_failed_pr_keeps_draft_recoverable():
    api = make_api(github=FakeGitHub(fail=True))
    csrf = session(api, "editor@example.test")
    draft_id = submit(api, csrf).body["draft"]["id"]
    preview = api.handle(
        "POST",
        "/admin/preview",
        {**cf_headers(token("editor@example.test")), "X-CSRF-Token": csrf},
        body_bytes({"draft_id": draft_id}),
    )
    assert preview.status == 202
    approver_csrf = session(api, "approver@example.test")
    approval = api.handle(
        "POST",
        "/admin/approve",
        {**cf_headers(token("approver@example.test")), "X-CSRF-Token": approver_csrf},
        body_bytes({"draft_id": draft_id}),
    )
    assert approval.status == 502
    recovered = api.drafts.get(draft_id)
    assert recovered is not None
    assert recovered["status"] == "approved"
    assert recovered["branch"] is None
    assert "simulated failure" not in str(approval.body)


def test_Final5_private_draft_idempotency_is_scoped_to_actor_and_payload():
    cfg = config(
        role_map={**ROLE_MAP, "editor2@example.test": "media_editor"},
    )
    audit = AuditLog(clock=lambda: FIXED_NOW)
    api = make_api(cfg, audit=audit)
    editor_a_csrf = session(api, "editor@example.test")
    editor_b_csrf = session(api, "editor2@example.test")
    marker = "PRIVATE_MARKER_EDITOR_A_9Z"
    forged = {
        "request_id": "shared-req-001",
        "title": "Editor A draft",
        "details": {"summary": marker, "private_notes": marker},
        "created_by": "admin@example.test",
        "actor_identity": "admin@example.test",
        "operation": "approve_content",
        "idempotency_key": "forged-global-key",
        "idempotency_payload_hash": "0" * 64,
    }
    first = submit(
        api,
        editor_a_csrf,
        email="editor@example.test",
        **forged,
    )
    assert first.status == 201, first.body
    draft_a = first.body["draft"]
    assert draft_a["id"] == first.body["draft"]["id"]
    assert draft_a["created_by"] == "editor@example.test"
    assert draft_a["actor_identity"] == "editor@example.test"
    assert draft_a["operation"] == "submit_draft"
    assert draft_a["request_id"] == "shared-req-001"
    assert draft_a["idempotency_payload_hash"] != "0" * 64
    assert len(draft_a["idempotency_payload_hash"]) == 64

    second = submit(
        api,
        editor_b_csrf,
        email="editor2@example.test",
        request_id="shared-req-001",
        title="Editor B draft",
        details={"summary": "Editor B only", "private_notes": "B private"},
    )
    assert second.status == 201, second.body
    draft_b = second.body["draft"]
    assert draft_b["id"] != draft_a["id"]
    assert draft_b["created_by"] == "editor2@example.test"
    assert draft_b["actor_identity"] == "editor2@example.test"
    assert marker not in json.dumps(second.body)
    assert api.drafts.count() == 2

    cross_read = api.handle(
        "GET",
        f"/admin/drafts/{draft_a['id']}",
        cf_headers(token("editor2@example.test")),
    )
    assert cross_read.status == 403
    cross_list = api.handle(
        "GET",
        "/admin/drafts",
        cf_headers(token("editor2@example.test")),
    )
    assert cross_list.status == 200
    assert marker not in json.dumps(cross_list.body)
    assert all(item["created_by"] == "editor2@example.test" for item in cross_list.body["drafts"])

    retry = submit(
        api,
        editor_a_csrf,
        email="editor@example.test",
        **forged,
    )
    assert retry.status == 200, retry.body
    assert retry.body["idempotent"] is True
    assert retry.body["draft"]["id"] == draft_a["id"]
    assert api.drafts.count() == 2
    assert len(audit.entries) == 2

    conflict = submit(
        api,
        editor_a_csrf,
        email="editor@example.test",
        request_id="shared-req-001",
        title="Editor A changed payload",
        details={"summary": marker, "private_notes": marker},
    )
    assert conflict.status == 409
    assert conflict.body["error"]["message"] == "request_id was already used with a different payload"
    assert api.drafts.count() == 2
    assert len(audit.entries) == 2
    assert [entry.actor for entry in audit.entries] == [
        "editor@example.test",
        "editor2@example.test",
    ]
    assert audit.verify() is True


def test_Final5_retry_checks_read_permission_and_ownership_after_role_changes(tmp_path):
    cfg = config(
        database_path=str(tmp_path / "ownership.sqlite3"),
        audit_path=str(tmp_path / "ownership-audit.jsonl"),
        role_map={**ROLE_MAP, "editor2@example.test": "media_editor"},
    )
    api = make_api(cfg)
    csrf = session(api, "editor@example.test")
    draft = submit(api, csrf, request_id="retry-owner-001").body["draft"]
    api.drafts.update(draft["id"], {"created_by": "editor2@example.test"})

    ownership_retry = submit(api, csrf, request_id="retry-owner-001")
    assert ownership_retry.status == 403
    assert api.drafts.count() == 1
    assert len(api.audit.entries) == 1

    role_cfg = config(role_map=dict(ROLE_MAP))
    role_api = make_api(role_cfg, audit=AuditLog(clock=lambda: FIXED_NOW))
    role_csrf = session(role_api, "editor@example.test")
    created = submit(role_api, role_csrf, request_id="retry-role-001")
    assert created.status == 201
    role_cfg.role_map["editor@example.test"] = "content_approver"
    role_retry = submit(role_api, role_csrf, request_id="retry-role-001")
    assert role_retry.status == 403
    assert role_api.drafts.count() == 1
    assert len(role_api.audit.entries) == 1


def test_Final5_sqlite_scope_includes_operation_and_payload_fingerprint(tmp_path):
    store = DraftStore(tmp_path / "scoped.sqlite3")
    base = {
        "id": "scope-1",
        "event_id": "his-touch-worship-experience-2026",
        "title": "Scoped draft",
        "change_type": "content",
        "details": {"summary": "Scoped"},
        "video_links": [],
        "media_requests": [],
        "created_by": "editor@example.test",
        "actor_identity": "editor@example.test",
        "operation": "submit_draft",
        "request_id": "operation-scope-001",
        "status": "draft",
        "revision": 1,
        "created_at": "2026-12-15T12:00:00Z",
    }
    first, created = store.create_idempotent(base)
    assert created is True
    assert first["id"] == "scope-1"
    assert len(first["idempotency_payload_hash"]) == 64

    second, created_second = store.create_idempotent(
        {
            **base,
            "id": "scope-2",
            "operation": "amend_draft",
            "title": "Different operation",
        }
    )
    assert created_second is True
    assert second["id"] == "scope-2"
    assert store.count() == 2

    retry, created_retry = store.create_idempotent(base)
    assert created_retry is False
    assert retry["id"] == "scope-1"
    with pytest.raises(ConflictError) as conflict:
        store.create_idempotent({**base, "id": "scope-3", "title": "Changed"})
    assert str(conflict.value) == "request_id was already used with a different payload"
    assert store.count() == 2


def test_Final5_legacy_idempotency_migration_backup_isolation_and_reopen(tmp_path):
    db_path = tmp_path / "admin.sqlite3"
    audit_path = tmp_path / "audit.jsonl"
    audit = AuditLog(audit_path, lambda: FIXED_NOW)
    audit.append(
        actor="legacy@example.test",
        role="administrator",
        source_revision=SOURCE_REVISION,
        action="legacy_action",
        target="legacy-target",
    )
    legacy_payload = {
        "id": "legacy-draft-1",
        "event_id": "his-touch-worship-experience-2026",
        "title": "Legacy draft",
        "change_type": "content",
        "details": {"summary": "Legacy body"},
        "video_links": [],
        "media_requests": [],
        "created_by": "Legacy@Example.Test",
        "status": "draft",
        "revision": 1,
        "created_at": "2026-12-01T00:00:00Z",
        "updated_at": "2026-12-01T00:00:00Z",
        "idempotency_key": "legacy-req-1",
    }
    second_payload = {
        "id": "legacy-draft-2",
        "event_id": "his-touch-worship-experience-2026",
        "title": "Legacy draft without request",
        "created_by": "editor@example.test",
        "status": "preview_requested",
        "revision": 2,
    }
    connection = sqlite3.connect(db_path)
    connection.executescript(
        """
        CREATE TABLE drafts (
            id TEXT PRIMARY KEY,
            payload TEXT NOT NULL,
            created_by TEXT NOT NULL,
            status TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1,
            idempotency_key TEXT UNIQUE,
            updated_at TEXT
        );
        CREATE TABLE gallery_prs (
            request_id TEXT PRIMARY KEY,
            payload TEXT NOT NULL
        );
        CREATE TABLE cleanups (
            id TEXT PRIMARY KEY,
            payload TEXT NOT NULL,
            requested_by TEXT NOT NULL,
            status TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1
        );
        """
    )
    connection.execute(
        "INSERT INTO drafts VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            "legacy-draft-1",
            json.dumps(legacy_payload),
            "Legacy@Example.Test",
            "draft",
            1,
            "legacy-req-1",
            "2026-12-01T00:00:00Z",
        ),
    )
    connection.execute(
        "INSERT INTO drafts VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            "legacy-draft-2",
            json.dumps(second_payload),
            "editor@example.test",
            "preview_requested",
            2,
            None,
            "2026-12-02T00:00:00Z",
        ),
    )
    connection.execute(
        "INSERT INTO gallery_prs VALUES (?, ?)",
        ("gallery-legacy-1", json.dumps({"request_id": "gallery-legacy-1", "status": "pr_created"})),
    )
    connection.execute(
        "INSERT INTO cleanups VALUES (?, ?, ?, ?, ?)",
        (
            "cleanup-legacy-1",
            json.dumps({"id": "cleanup-legacy-1", "requested_by": "legacy@example.test"}),
            "legacy@example.test",
            "pending_approval",
            1,
        ),
    )
    connection.commit()
    connection.close()

    cfg = config(
        database_path=str(db_path),
        audit_path=str(audit_path),
        role_map={**ROLE_MAP, "editor2@example.test": "media_editor"},
    )
    api = make_api(cfg)
    assert api.drafts.migrated is True
    backup = api.drafts.backup_path
    assert backup is not None
    assert backup.exists()
    assert backup.name.startswith("admin.sqlite3.pre-scoped-idempotency.")
    assert backup.name.endswith(".bak")

    backup_connection = sqlite3.connect(backup)
    backup_columns = [
        row[1] for row in backup_connection.execute("PRAGMA table_info(drafts)")
    ]
    assert "idempotency_key" in backup_columns
    assert "actor_identity" not in backup_columns
    assert backup_connection.execute("SELECT COUNT(*) FROM drafts").fetchone()[0] == 2
    assert backup_connection.execute("SELECT COUNT(*) FROM gallery_prs").fetchone()[0] == 1
    assert backup_connection.execute("SELECT COUNT(*) FROM cleanups").fetchone()[0] == 1
    assert backup_connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    backup_connection.close()

    columns = [
        row["name"]
        for row in api.drafts._connection.execute("PRAGMA table_info(drafts)")
    ]
    assert {"actor_identity", "operation", "request_id", "idempotency_payload_hash"}.issubset(columns)
    assert "idempotency_key" not in columns
    unique_scope = []
    for index in api.drafts._connection.execute("PRAGMA index_list(drafts)"):
        if index["unique"]:
            index_columns = tuple(
                row["name"]
                for row in api.drafts._connection.execute(
                    f'PRAGMA index_info("{index["name"]}")'
                )
            )
            if index_columns == ("actor_identity", "operation", "request_id"):
                unique_scope.append(index_columns)
    assert unique_scope == [("actor_identity", "operation", "request_id")]
    assert api.drafts._connection.execute("SELECT COUNT(*) FROM drafts").fetchone()[0] == 2
    assert api.drafts._connection.execute("SELECT COUNT(*) FROM gallery_prs").fetchone()[0] == 1
    assert api.drafts._connection.execute("SELECT COUNT(*) FROM cleanups").fetchone()[0] == 1

    migrated = api.drafts.find_by_idempotency(
        "legacy@example.test",
        "submit_draft",
        "legacy-req-1",
    )
    assert migrated is not None
    assert migrated["id"] == "legacy-draft-1"
    assert migrated["actor_identity"] == "legacy@example.test"
    assert migrated["operation"] == "submit_draft"
    assert migrated["request_id"] == "legacy-req-1"
    assert migrated["idempotency_payload_hash"] == idempotency_payload_hash(legacy_payload)
    assert api.drafts.find_by_idempotency(
        "legacy@example.test",
        "submit_draft",
        "legacy-req-1",
    )["idempotency_payload_hash"] == idempotency_payload_hash(legacy_payload)
    assert [entry.action for entry in api.audit.entries] == ["legacy_action"]
    assert api.audit.verify() is True

    editor_a_csrf = session(api, "editor@example.test")
    editor_b_csrf = session(api, "editor2@example.test")
    scoped_a_payload = {
        "request_id": "legacy-req-1",
        "title": "Scoped A after migration",
        "details": {"summary": "A"},
    }
    scoped_b_payload = {
        "request_id": "legacy-req-1",
        "title": "Scoped B after migration",
        "details": {"summary": "B"},
    }
    created_a = submit(
        api,
        editor_a_csrf,
        email="editor@example.test",
        **scoped_a_payload,
    )
    created_b = submit(
        api,
        editor_b_csrf,
        email="editor2@example.test",
        **scoped_b_payload,
    )
    assert created_a.status == 201, created_a.body
    assert created_b.status == 201, created_b.body
    assert created_a.body["draft"]["id"] != created_b.body["draft"]["id"]
    assert created_a.body["draft"]["id"] != "legacy-draft-1"
    assert created_b.body["draft"]["id"] != "legacy-draft-1"
    assert api.drafts.count() == 4
    assert submit(
        api,
        editor_a_csrf,
        email="editor@example.test",
        **scoped_a_payload,
    ).status == 200
    assert submit(
        api,
        editor_a_csrf,
        email="editor@example.test",
        request_id="legacy-req-1",
        title="Changed after migration",
        details={"summary": "A"},
    ).status == 409
    assert api.drafts.count() == 4
    assert api.audit.verify() is True

    backups = sorted(tmp_path.glob("*.bak"))
    assert backups == [backup]
    restarted = make_api(cfg)
    assert restarted.drafts.migrated is False
    assert restarted.drafts.backup_path is None
    assert sorted(tmp_path.glob("*.bak")) == backups
    assert restarted.audit.verify() is True
    assert len(restarted.audit.entries) == 3
    assert restarted.drafts.find_by_idempotency(
        "editor@example.test",
        "submit_draft",
        "legacy-req-1",
    )["id"] == created_a.body["draft"]["id"]
    assert restarted.drafts.find_by_idempotency(
        "editor2@example.test",
        "submit_draft",
        "legacy-req-1",
    )["id"] == created_b.body["draft"]["id"]


def test_Final5_concurrent_scoped_idempotency_restart_and_audit_chain(tmp_path):
    cfg = config(
        database_path=str(tmp_path / "race.sqlite3"),
        audit_path=str(tmp_path / "race-audit.jsonl"),
        role_map={**ROLE_MAP, "editor2@example.test": "media_editor"},
    )
    audit = AuditLog(cfg.audit_path, cfg.clock)
    api0 = make_api(cfg, audit=audit)
    editor_a_csrf = session(api0, "editor@example.test")
    editor_b_csrf = session(api0, "editor2@example.test")
    apis = [make_api(cfg, audit=audit) for _ in range(4)]

    errors: list[BaseException] = []

    def run_batch(specs):
        barrier = threading.Barrier(len(specs))
        responses = [None] * len(specs)

        def worker(index, api, email, csrf, overrides):
            try:
                barrier.wait()
                responses[index] = submit(
                    api,
                    csrf,
                    email=email,
                    **overrides,
                )
            except BaseException as exc:
                errors.append(exc)

        threads = [
            threading.Thread(
                target=worker,
                args=(index, api, email, csrf, overrides),
            )
            for index, (api, email, csrf, overrides) in enumerate(specs)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return responses

    same_payload = {
        "request_id": "race-001",
        "title": "Race 001",
        "details": {"summary": "Same actor same payload"},
    }
    race_responses = run_batch(
        [
            (api, "editor@example.test", editor_a_csrf, same_payload)
            for api in apis
        ]
    )
    assert errors == []
    assert sorted(response.status for response in race_responses) == [200, 200, 200, 201]
    race_ids = {response.body["draft"]["id"] for response in race_responses}
    assert len(race_ids) == 1
    assert len([r for r in race_responses if r.status == 201]) == 1
    assert all(r.body.get("idempotent") is True for r in race_responses if r.status == 200)
    assert api0.drafts.count() == 1

    shared_specs = []
    for index, api in enumerate(apis):
        if index % 2 == 0:
            shared_specs.append(
                (
                    api,
                    "editor@example.test",
                    editor_a_csrf,
                    {
                        "request_id": "race-shared",
                        "title": "Shared A",
                        "details": {"summary": "A"},
                    },
                )
            )
        else:
            shared_specs.append(
                (
                    api,
                    "editor2@example.test",
                    editor_b_csrf,
                    {
                        "request_id": "race-shared",
                        "title": "Shared B",
                        "details": {"summary": "B"},
                    },
                )
            )
    shared_responses = run_batch(shared_specs)
    assert errors == []
    a_responses = [shared_responses[0], shared_responses[2]]
    b_responses = [shared_responses[1], shared_responses[3]]
    assert sorted(response.status for response in a_responses) == [200, 201]
    assert sorted(response.status for response in b_responses) == [200, 201]
    a_ids = {response.body["draft"]["id"] for response in a_responses}
    b_ids = {response.body["draft"]["id"] for response in b_responses}
    assert len(a_ids) == 1
    assert len(b_ids) == 1
    assert a_ids.isdisjoint(b_ids)
    assert a_responses[0].body["draft"]["created_by"] == "editor@example.test"
    assert b_responses[0].body["draft"]["created_by"] == "editor2@example.test"
    assert api0.drafts.count() == 3
    assert api0.audit.verify() is True
    assert len(api0.audit.entries) == 3
    assert [entry.action for entry in api0.audit.entries] == [
        "draft_submitted",
        "draft_submitted",
        "draft_submitted",
    ]

    restarted = make_api(cfg)
    assert restarted.drafts.count() == 3
    assert restarted.audit.verify() is True
    assert len(restarted.audit.entries) == 3
    restart_csrf = session(restarted, "editor@example.test")
    retry = submit(
        restarted,
        restart_csrf,
        email="editor@example.test",
        **same_payload,
    )
    assert retry.status == 200
    assert retry.body["idempotent"] is True
    assert retry.body["draft"]["id"] == next(iter(race_ids))
    conflict = submit(
        restarted,
        restart_csrf,
        email="editor@example.test",
        request_id="race-001",
        title="Race 001 changed",
        details={"summary": "Different"},
    )
    assert conflict.status == 409
    assert conflict.body["error"]["message"] == "request_id was already used with a different payload"
    assert restarted.drafts.count() == 3
    assert len(restarted.audit.entries) == 3
    cross_read = restarted.handle(
        "GET",
        f"/admin/drafts/{next(iter(b_ids))}",
        cf_headers(token("editor@example.test")),
    )
    assert cross_read.status == 403


def test_Correction4_canonical_event_draft_uses_revision_checks_and_canonical_target():
    github = FakeGitHub()
    api = make_api(github=github)
    editor_csrf = session(api, "editor@example.test")
    submitted = submit(
        api,
        editor_csrf,
        target_type="event",
        event_id="his-touch-worship-experience-2026",
        title="Canonical event title",
        details={"summary": "Canonical summary", "private_notes": "PRIVATE-NOTE-4"},
        expected_revision=1,
    )
    assert submitted.status == 201, submitted.body
    draft = submitted.body["draft"]
    assert draft["target_type"] == "event"
    assert draft["target_id"] == "his-touch-worship-experience-2026"
    assert draft["event_id"] == "his-touch-worship-experience-2026"
    draft_id = draft["id"]

    stale_preview = api.handle(
        "POST",
        "/admin/preview",
        {**cf_headers(token("editor@example.test")), "X-CSRF-Token": editor_csrf},
        body_bytes({"draft_id": draft_id, "expected_revision": 99}),
    )
    assert stale_preview.status == 409

    preview = api.handle(
        "POST",
        "/admin/preview",
        {**cf_headers(token("editor@example.test")), "X-CSRF-Token": editor_csrf},
        body_bytes({"draft_id": draft_id, "expected_revision": draft["revision"]}),
    )
    assert preview.status == 202, preview.body
    preview_revision = preview.body["draft"]["revision"]

    approver_csrf = session(api, "approver@example.test")
    approval = api.handle(
        "POST",
        "/admin/approve",
        {**cf_headers(token("approver@example.test")), "X-CSRF-Token": approver_csrf},
        body_bytes({"draft_id": draft_id, "expected_revision": preview_revision}),
    )
    assert approval.status == 200, approval.body
    assert len(github.calls) == 1
    assert github.calls[0]["target_type"] == "event"
    assert github.calls[0]["approved_by"] == "approver@example.test"


def test_Correction4_gallery_preview_does_not_offer_requester_self_approval(tmp_path):
    import struct
    import zlib

    def tiny_png() -> bytes:
        def chunk(tag: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

        raw = b"\x00" + bytes([20, 60, 140]) * 2
        ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw * 2)) + chunk(b"IEND", b"")

    cfg = replace(
        config(),
        data_dir=str(tmp_path),
        database_path=str(tmp_path / "admin.sqlite3"),
        audit_path=str(tmp_path / "audit.jsonl"),
    )
    from admin_worker.gallery_media import GalleryService, LocalGalleryStorage

    event_id = "his-touch-worship-experience-2026"
    service = GalleryService(
        LocalGalleryStorage(tmp_path / "gallery"),
        clock=cfg.clock,
        max_file_bytes=5000,
        max_total_bytes=50000,
        max_dimension=1000,
    )
    seeded = service.initialize_event(
        event_id,
        poster_path=f"assets/images/events/{event_id}/poster.png",
        poster_alt="Event poster",
        poster_data=tiny_png(),
        gallery=[
            {
                "path": f"assets/images/events/{event_id}/old.png",
                "alt": "Old staged image",
                "layout": "portrait",
                "data": tiny_png(),
            }
        ],
        source_revision=SOURCE_REVISION,
    )
    api = AdminAPI(
        cfg,
        github=FakeGitHub(),
        audit=AuditLog(cfg.audit_path, cfg.clock),
        gallery=service,
        environ={},
    )
    manifest_hash = seeded["manifest_sha256"]

    csrf = session(api, "admin@example.test")
    created = api.handle(
        "POST",
        "/admin/gallery/replacements",
        {**cf_headers(token("admin@example.test")), "X-CSRF-Token": csrf},
        body_bytes(
            {
                "event_id": event_id,
                "images": [
                    {
                        "path": f"assets/images/events/{event_id}/new.png",
                        "data_base64": base64.b64encode(tiny_png()).decode("ascii"),
                        "alt": "New staged image",
                        "layout": "portrait",
                    }
                ],
                "expected_image_count": 1,
                "expected_manifest_hash": manifest_hash,
                "source_commit_sha": SOURCE_REVISION,
            }
        ),
    )
    assert created.status == 201, created.body
    request_id = created.body["replacement"]["id"]
    own_preview = api.handle(
        "GET",
        f"/admin/gallery/replacements/{request_id}/preview",
        cf_headers(token("admin@example.test")),
    )
    assert own_preview.status == 200, own_preview.body
    assert 'Independent approval' not in own_preview.body["html"]
    approver_preview = api.handle(
        "GET",
        f"/admin/gallery/replacements/{request_id}/preview",
        cf_headers(token("approver@example.test")),
    )
    assert approver_preview.status == 200, approver_preview.body
    assert 'Independent approval' in approver_preview.body["html"]
