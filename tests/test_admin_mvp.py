"""pytest tests for Stage 5 - access-protected admin MVP (AT20-AT22, REG05)."""

from __future__ import annotations

import base64
import json
import os
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build
from admin_worker.app import AdminAPI
from admin_worker.audit import AuditLog
from admin_worker.auth import (
    AdminConfig,
    MockAuthForbidden,
    StaticJwksProvider,
)
from admin_worker.github_app import GitHubAppAdapter, GitHubAppError, public_payload_sha256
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
