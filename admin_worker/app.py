from __future__ import annotations

import copy
import json
import os
import re
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Protocol

from jinja2 import Environment, FileSystemLoader, select_autoescape

from scripts.event_videos import EventVideoError, youtube_video_id

from .audit import AuditEntry, AuditLog, utc_timestamp
from .auth import (
    AdminConfig,
    AuthError,
    ConfigurationError,
    CsrfProtector,
    ForbiddenError,
    Identity,
    build_authenticator,
    check_origin,
    guard_mock_auth,
)
from .gallery_media import (
    CleanupDisabledError,
    GalleryDisabledError,
    GalleryError,
    GalleryService,
    GalleryValidationError,
    LocalGalleryStorage,
    RevisionConflictError,
)
from .github_app import GitHubAppError, GitHubPR, public_payload_sha256
from .idempotency import (
    DEFAULT_OPERATION,
    idempotency_payload_hash,
    normalize_actor_identity,
    normalize_operation,
    normalize_request_id,
    valid_payload_hash,
)
from .rbac import require_permission


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DRAFT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
EVENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,79}$")
CHANGE_TYPES = frozenset({"content", "media", "code", "template", "script"})
PROTECTED_DRAFT_FIELDS = frozenset(
    {
        "approved_by",
        "approval_status",
        "approved_at",
        "created_by",
        "created_by_role",
        "created_at",
        "updated_at",
        "source_revision",
        "status",
        "actor_identity",
        "operation",
        "idempotency_key",
        "idempotency_payload_hash",
    }
)


class ApiError(Exception):
    status = 400
    code = "bad_request"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(ApiError):
    status = 404
    code = "not_found"


class ConflictError(ApiError):
    status = 409
    code = "conflict"


def _normalized_draft_scope(draft: Mapping[str, Any]) -> tuple[str, str, str | None]:
    return (
        normalize_actor_identity(
            draft.get("actor_identity") or draft.get("created_by")
        ),
        normalize_operation(draft.get("operation"), default=DEFAULT_OPERATION),
        normalize_request_id(
            draft.get("request_id") or draft.get("idempotency_key")
        ),
    )


def _same_actor(left: Any, right: Any) -> bool:
    normalized_left = normalize_actor_identity(left)
    return bool(normalized_left) and normalized_left == normalize_actor_identity(right)


@dataclass(frozen=True)
class Response:
    status: int
    body: Mapping[str, Any]
    headers: Mapping[str, str] = field(default_factory=dict)


class GitHubAdapter(Protocol):
    def create_draft_pr(self, draft: Mapping[str, Any]) -> GitHubPR: ...


class DraftStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._drafts: dict[str, dict[str, Any]] = {}

    def create_idempotent(
        self,
        draft: Mapping[str, Any],
    ) -> tuple[dict[str, Any], bool]:
        item = copy.deepcopy(dict(draft))
        item.setdefault("revision", 1)
        actor_identity, operation, request_id = _normalized_draft_scope(item)
        payload_hash = idempotency_payload_hash(item)
        item["actor_identity"] = actor_identity
        item["operation"] = operation
        if request_id is not None:
            item["request_id"] = request_id
        item["idempotency_payload_hash"] = payload_hash
        with self._lock:
            if request_id is not None:
                for existing in self._drafts.values():
                    if _normalized_draft_scope(existing) == (
                        actor_identity,
                        operation,
                        request_id,
                    ):
                        stored_hash = valid_payload_hash(
                            existing.get("idempotency_payload_hash")
                        ) or idempotency_payload_hash(existing)
                        if stored_hash != payload_hash:
                            raise ConflictError(
                                "request_id was already used with a different payload"
                            )
                        return copy.deepcopy(existing), False
            draft_id = str(item["id"])
            if draft_id in self._drafts:
                raise ConflictError("A draft with this identifier already exists.")
            self._drafts[draft_id] = item
            return copy.deepcopy(item), True

    def create(self, draft: Mapping[str, Any]) -> dict[str, Any]:
        stored, _created = self.create_idempotent(draft)
        return stored

    def get(self, draft_id: str) -> dict[str, Any] | None:
        with self._lock:
            draft = self._drafts.get(draft_id)
            return copy.deepcopy(draft) if draft else None

    def find_by_idempotency(
        self,
        actor_identity: str,
        operation: str,
        request_id: str,
    ) -> dict[str, Any] | None:
        actor = normalize_actor_identity(actor_identity)
        op = normalize_operation(operation, default=DEFAULT_OPERATION)
        request = normalize_request_id(request_id)
        if not actor or request is None:
            return None
        with self._lock:
            for draft in self._drafts.values():
                if _normalized_draft_scope(draft) == (actor, op, request):
                    return copy.deepcopy(draft)
        return None

    def update(self, draft_id: str, changes: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            draft = self._drafts.get(draft_id)
            if draft is None:
                raise NotFoundError("Draft not found.")
            draft.update(copy.deepcopy(dict(changes)))
            return copy.deepcopy(draft)

    def list_for(self, identity: Identity) -> list[dict[str, Any]]:
        with self._lock:
            drafts = [
                copy.deepcopy(draft)
                for draft in self._drafts.values()
                if identity.role in {"content_approver", "administrator"}
                or _same_actor(draft.get("created_by"), identity.email)
            ]
        return sorted(drafts, key=lambda item: (item["created_at"], item["id"]))

    def count(self) -> int:
        with self._lock:
            return len(self._drafts)


class CleanupStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: dict[str, dict[str, Any]] = {}

    def create(self, request: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            request_id = str(request["id"])
            self._requests[request_id] = copy.deepcopy(dict(request))
            return copy.deepcopy(self._requests[request_id])

    def get(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            request = self._requests.get(request_id)
            return copy.deepcopy(request) if request else None

    def update(self, request_id: str, changes: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            request = self._requests.get(request_id)
            if request is None:
                raise NotFoundError("Cleanup request not found.")
            request.update(copy.deepcopy(dict(changes)))
            return copy.deepcopy(request)


def _header(headers: Mapping[str, str], name: str) -> str | None:
    wanted = name.casefold()
    for key, value in headers.items():
        if key.casefold() == wanted:
            return value
    return None


def _require_string(value: Any, field_name: str, *, maximum: int = 500) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ApiError(f"{field_name} is required.")
    text = value.strip()
    if len(text) > maximum:
        raise ApiError(f"{field_name} is too long.")
    return text


def _optional_string(value: Any, field_name: str, *, maximum: int = 2000) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ApiError(f"{field_name} must be text.")
    text = value.strip()
    if len(text) > maximum:
        raise ApiError(f"{field_name} is too long.")
    return text or None


def _validate_video_links(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ApiError("video_links must be a list.")
    links: list[str] = []
    for item in value:
        link = _require_string(item, "video_links item", maximum=500)
        try:
            youtube_video_id(link)
        except EventVideoError as exc:
            raise ApiError("Every video link must be a valid YouTube URL.") from exc
        links.append(link)
    return links


def _validate_media_requests(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ApiError("media_requests must be a list.")
    requests: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise ApiError("Each media request must be an object.")
        path = _require_string(item.get("path"), "media request path", maximum=300)
        if path.startswith("/") or "\\" in path or ".." in path.split("/"):
            raise ApiError("Media request paths must be relative staging paths.")
        request = {"path": path}
        alt = _optional_string(item.get("alt"), "media request alt text", maximum=500)
        if alt:
            request["alt"] = alt
        requests.append(request)
    return requests


def _validate_details(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ApiError("details must be an object.")
    encoded = json.dumps(value, ensure_ascii=False)
    if len(encoded.encode("utf-8")) > 100_000:
        raise ApiError("details is too large.")
    return copy.deepcopy(value)


class AdminAPI:
    def __init__(
        self,
        config: AdminConfig,
        *,
        authenticator: Any | None = None,
        github: GitHubAdapter | None = None,
        audit: AuditLog | None = None,
        drafts: DraftStore | None = None,
        cleanups: CleanupStore | None = None,
        gallery: GalleryService | None = None,
        gallery_storage: LocalGalleryStorage | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self.config = config
        self.environ = dict(os.environ if environ is None else environ)
        if config.auth_mode.strip().lower() == "mock":
            guard_mock_auth(config, self.environ)
        self.authenticator = authenticator or build_authenticator(config, self.environ)
        self.csrf = CsrfProtector(config)
        from .store import CleanupStore as SQLiteCleanupStore
        from .store import DraftStore as SQLiteDraftStore

        self.github = github
        self.audit = audit or AuditLog(config.audit_path, config.clock)
        data_dir = Path(config.data_dir) if config.data_dir else None
        database_path = (
            Path(config.database_path)
            if config.database_path
            else (data_dir / "admin.sqlite3" if data_dir else None)
        )
        from .store import GalleryPRStore

        self.drafts = drafts or SQLiteDraftStore(database_path)
        self.cleanups = cleanups or SQLiteCleanupStore(database_path)
        self.gallery_prs = GalleryPRStore(database_path)
        self.templates = Environment(
            loader=FileSystemLoader(str(Path(__file__).parent / "templates")),
            autoescape=select_autoescape(["html"]),
        )
        self.private_media_dir = (
            Path(config.private_media_dir)
            if config.private_media_dir
            else (data_dir / "media" if data_dir else None)
        )
        self.gallery = gallery
        media_root = config.gallery_backup_root or self.private_media_dir
        if self.gallery is None and (gallery_storage is not None or media_root):
            storage = gallery_storage or LocalGalleryStorage(
                str(media_root),
                private_backups_enabled=bool(config.gallery_backup_root),
            )
            self.gallery = GalleryService(
                storage,
                audit=self.audit,
                clock=config.clock,
                cleanup_days=config.gallery_cleanup_days,
                max_file_bytes=config.gallery_max_file_bytes,
                max_total_bytes=config.gallery_max_total_bytes,
                max_dimension=config.gallery_max_dimension,
            )

    def handle(
        self,
        method: str,
        path: str,
        headers: Mapping[str, str],
        body: bytes = b"",
        environ: Mapping[str, str] | None = None,
    ) -> Response:
        request_environ = dict(self.environ if environ is None else environ)
        try:
            identity = self.authenticator.authenticate(headers, request_environ)
            check_origin(self.config, headers)
            route = path.split("?", 1)[0].rstrip("/") or "/"
            if method.upper() == "POST" and route != "/admin/session":
                token = _header(headers, "X-CSRF-Token")
                if not self.csrf.verify(token, identity):
                    raise ForbiddenError("A valid CSRF token is required.")
            return self._dispatch(method.upper(), route, identity, headers, body)
        except AuthError as exc:
            return self._error(exc.status, exc.code, exc.message)
        except ApiError as exc:
            return self._error(exc.status, exc.code, exc.message)
        except GalleryError as exc:
            return self._error(exc.status, exc.code, exc.message)
        except GitHubAppError:
            return self._error(502, "github_error", "The draft pull request could not be created.")
        except ConfigurationError:
            return self._error(500, "configuration_error", "The admin service is not configured.")
        except (ValueError, TypeError, json.JSONDecodeError):
            return self._error(400, "bad_request", "The request body is invalid.")

    def _dispatch(
        self,
        method: str,
        route: str,
        identity: Identity,
        headers: Mapping[str, str],
        body: bytes,
    ) -> Response:
        if method == "POST" and route == "/admin/session":
            return self._session(identity)
        if method == "GET" and route == "/admin":
            return self._staff_dashboard(identity)
        match = re.fullmatch(r"/admin/(?:drafts|preview)/([A-Za-z0-9_-]+)", route)
        if method == "GET" and match:
            return self._staff_draft(identity, match.group(1))
        if method == "GET" and route == "/admin/drafts":
            return self._read_drafts(identity)
        if method == "POST" and route == "/admin/reject":
            return self._reject_content(identity, body)
        if method == "POST" and route == "/admin/drafts":
            return self._submit_draft(identity, body)
        if method == "POST" and route == "/admin/preview":
            return self._request_preview(identity, body)
        if method == "POST" and route == "/admin/approve":
            return self._approve_content(identity, body)
        if method == "POST" and route == "/admin/cleanup":
            return self._request_cleanup(identity, body)
        match = re.fullmatch(r"/admin/cleanup/([A-Za-z0-9_-]+)/approve", route)
        if method == "POST" and match:
            return self._approve_cleanup(identity, match.group(1), body)
        match = re.fullmatch(r"/admin/gallery/events/([a-z0-9][a-z0-9-]{1,79})", route)
        if method == "GET" and match:
            return self._read_gallery(identity, match.group(1))
        if method == "POST" and route == "/admin/gallery/replacements":
            return self._create_gallery_replacement(identity, body)
        match = re.fullmatch(r"/admin/gallery/replacements/([A-Za-z0-9_-]+)/preview", route)
        if method == "GET" and match:
            return self._gallery_preview(identity, match.group(1))
        match = re.fullmatch(r"/admin/gallery/replacements/([A-Za-z0-9_-]+)/approve", route)
        if method == "POST" and match:
            return self._approve_gallery_replacement(identity, match.group(1), body)
        match = re.fullmatch(r"/admin/gallery/replacements/([A-Za-z0-9_-]+)/publish", route)
        if method == "POST" and match:
            return self._publish_gallery_replacement(identity, match.group(1), body)
        if method == "POST" and route == "/admin/gallery/rollback":
            return self._rollback_gallery(identity, body)
        if method == "POST" and route == "/admin/gallery/cleanup/preview":
            return self._preview_gallery_cleanup(identity, body)
        if method == "POST" and route == "/admin/gallery/cleanup/requests":
            return self._request_gallery_cleanup(identity, body)
        match = re.fullmatch(r"/admin/gallery/cleanup/requests/([A-Za-z0-9_-]+)/approve", route)
        if method == "POST" and match:
            return self._approve_gallery_cleanup(identity, match.group(1), body)
        return self._error(404, "not_found", "Route not found.")

    def _session(self, identity: Identity) -> Response:
        return Response(
            200,
            {
                "actor": identity.email,
                "role": identity.role,
                "csrf_token": self.csrf.issue(identity),
                "source_revision": self.config.source_revision,
                "expires_in": 3600,
            },
        )

    def _html(self, status: int, html: str) -> Response:
        return Response(
            status,
            {"html": html},
            {
                "Content-Type": "text/html; charset=utf-8",
                "Cache-Control": "no-store, private",
            },
        )

    def _can_read_draft(self, identity: Identity, draft: Mapping[str, Any]) -> bool:
        if identity.role in {"content_approver", "administrator"}:
            return True
        return _same_actor(draft.get("created_by"), identity.email)

    def _staff_dashboard(self, identity: Identity) -> Response:
        require_permission(identity, "read_drafts")
        drafts = self.drafts.list_for(identity)
        groups = {"pending": [], "preview_requested": [], "approved": [], "rejected": []}
        for draft in drafts:
            status = draft.get("status", "draft")
            if status in {"draft", "pending"}:
                groups["pending"].append(draft)
            elif status in groups:
                groups[status].append(draft)
            elif status in {"preview_ready", "preview"}:
                groups["preview_requested"].append(draft)
        html = self.templates.get_template("staff_dashboard.html").render(
            identity=identity,
            groups=groups,
            csrf_token=self.csrf.issue(identity),
            can_approve=identity.role in {"content_approver", "administrator"},
            is_admin=identity.role == "administrator",
        )
        return self._html(200, html)

    def _staff_draft(self, identity: Identity, draft_id: str) -> Response:
        require_permission(identity, "read_drafts")
        draft = self._draft(draft_id)
        if not self._can_read_draft(identity, draft):
            raise ForbiddenError("You cannot read this private draft.")
        can_approve = (
            identity.role in {"content_approver", "administrator"}
            and draft.get("created_by") != identity.email
            and draft.get("status") == "preview_requested"
        )
        html = self.templates.get_template("staff_draft.html").render(
            identity=identity,
            draft=draft,
            csrf_token=self.csrf.issue(identity),
            can_approve=can_approve,
            is_admin=identity.role == "administrator",
        )
        return self._html(200, html)

    def _read_drafts(self, identity: Identity) -> Response:
        require_permission(identity, "read_drafts")
        return Response(200, {"drafts": self.drafts.list_for(identity)})

    def _submit_draft(self, identity: Identity, body: bytes) -> Response:
        require_permission(identity, "submit_draft")
        if not self.config.source_revision:
            raise ConfigurationError("A server-side source revision is required.")
        payload = self._json_body(body)
        if not self._is_allowed_submitter(identity, payload):
            raise ForbiddenError("Your role is not permitted to submit this change.")
        event_id = _require_string(payload.get("event_id"), "event_id", maximum=80)
        if not EVENT_ID_RE.fullmatch(event_id):
            raise ApiError("event_id is invalid.")
        title = _require_string(payload.get("title"), "title", maximum=200)
        change_type = _optional_string(payload.get("change_type"), "change_type", maximum=30) or "content"
        change_type = change_type.lower()
        if change_type not in CHANGE_TYPES:
            raise ApiError("change_type is invalid.")
        if change_type in {"code", "template", "script"}:
            require_permission(identity, "modify_code")
        details = _validate_details(payload.get("details"))
        video_links = _validate_video_links(payload.get("video_links"))
        media_requests = _validate_media_requests(payload.get("media_requests"))
        request_id = normalize_request_id(
            _optional_string(payload.get("request_id"), "request_id", maximum=120)
        )
        actor_identity = normalize_actor_identity(identity.email)
        operation = normalize_operation(DEFAULT_OPERATION)
        normalized_fields = {
            "event_id": event_id,
            "title": title,
            "change_type": change_type,
            "details": details,
            "video_links": video_links,
            "media_requests": media_requests,
        }
        payload_hash = idempotency_payload_hash(normalized_fields)
        if request_id:
            existing = self.drafts.find_by_idempotency(
                actor_identity,
                operation,
                request_id,
            )
            if existing is not None:
                return self._idempotent_retry(identity, existing, payload_hash)
        now = utc_timestamp(self.config.clock)
        draft_id = uuid.uuid4().hex
        draft: dict[str, Any] = {
            "id": draft_id,
            **normalized_fields,
            "status": "draft",
            "approval_status": "pending",
            "approved_by": None,
            "approved_at": None,
            "created_by": identity.email,
            "created_by_role": identity.role,
            "created_at": now,
            "updated_at": now,
            "source_revision": self.config.source_revision,
            "branch": None,
            "commit_sha": None,
            "pr_number": None,
            "pr_url": None,
            "revision": 1,
            "actor_identity": actor_identity,
            "operation": operation,
            "request_id": request_id,
            "idempotency_payload_hash": payload_hash,
        }
        create_idempotent = getattr(self.drafts, "create_idempotent", None)
        if create_idempotent is not None:
            stored, created = create_idempotent(draft)
        else:
            stored = self.drafts.create(draft)
            created = True
        if not created:
            return self._idempotent_retry(identity, stored, payload_hash)
        self._record(identity, "draft_submitted", draft_id, None, {"event_id": event_id})
        return Response(201, {"draft": stored})

    def _idempotent_retry(
        self,
        identity: Identity,
        existing: Mapping[str, Any],
        expected_hash: str,
    ) -> Response:
        require_permission(identity, "read_drafts")
        if not self._can_read_draft(identity, existing):
            raise ForbiddenError("You cannot read this private draft.")
        stored_hash = valid_payload_hash(existing.get("idempotency_payload_hash"))
        if stored_hash is None:
            stored_hash = idempotency_payload_hash(existing)
        if stored_hash != expected_hash:
            raise ConflictError("request_id was already used with a different payload")
        return Response(200, {"draft": copy.deepcopy(dict(existing)), "idempotent": True})

    def _request_preview(self, identity: Identity, body: bytes) -> Response:
        require_permission(identity, "request_preview")
        payload = self._json_body(body)
        draft_id = _require_string(payload.get("draft_id"), "draft_id", maximum=80)
        draft = self._draft(draft_id)
        if identity.role == "media_editor" and not _same_actor(
            draft["created_by"], identity.email
        ):
            raise ForbiddenError("You can only request previews for your own drafts.")
        if draft["status"] not in {"draft", "preview_requested"}:
            raise ConflictError("This draft is not in a previewable state.")
        now = utc_timestamp(self.config.clock)
        updated = self.drafts.update(
            draft_id,
            {
                "status": "preview_requested",
                "updated_at": now,
                "preview_requested_by": identity.email,
                "preview_requested_at": now,
            },
            expected_revision=draft.get("revision"),
        )
        self._record(identity, "preview_requested", draft_id, draft.get("commit_sha"), {})
        return Response(202, {"draft": updated})

    def _approve_content(self, identity: Identity, body: bytes) -> Response:
        require_permission(identity, "approve_content")
        payload = self._json_body(body)
        draft_id = _require_string(payload.get("draft_id"), "draft_id", maximum=80)
        draft = self._draft(draft_id)
        if _same_actor(draft["created_by"], identity.email):
            raise ForbiddenError("Self-approval is not permitted.")
        if draft["status"] != "preview_requested":
            raise ConflictError("A preview must be requested before content approval.")
        now = utc_timestamp(self.config.clock)
        approved_revision = int(draft.get("revision", 1)) + 1
        approved_hash = public_payload_sha256(draft)
        updated = self.drafts.update(
            draft_id,
            {
                "status": "approved",
                "approval_status": "approved",
                "approved_by": identity.email,
                "approved_at": now,
                "approved_revision": approved_revision,
                "approved_content_sha256": approved_hash,
                "updated_at": now,
            },
            expected_revision=draft.get("revision"),
        )
        if self.github is not None:
            result = self.github.create_draft_pr(updated)
            updated = self.drafts.attach_pr(
                draft_id,
                {
                    "branch": result.branch,
                    "commit_sha": result.commit_sha,
                    "pr_number": result.pr_number,
                    "pr_url": result.pr_url,
                },
            )
        self._record(identity, "content_approved", draft_id, updated.get("commit_sha"), {})
        return Response(200, {"draft": updated})

    def _reject_content(self, identity: Identity, body: bytes) -> Response:
        require_permission(identity, "approve_content")
        payload = self._json_body(body)
        draft_id = _require_string(payload.get("draft_id"), "draft_id", maximum=80)
        draft = self._draft(draft_id)
        if _same_actor(draft["created_by"], identity.email):
            raise ForbiddenError("Self-review is not permitted.")
        if draft["status"] not in {"preview_requested", "approved"}:
            raise ConflictError("This draft is not in a reviewable state.")
        reason = _optional_string(payload.get("reason"), "reason", maximum=500)
        now = utc_timestamp(self.config.clock)
        updated = self.drafts.update(
            draft_id,
            {
                "status": "rejected",
                "approval_status": "rejected",
                "rejected_by": identity.email,
                "rejected_at": now,
                "rejection_reason": reason,
                "updated_at": now,
            },
            expected_revision=draft.get("revision"),
        )
        self._record(identity, "content_rejected", draft_id, draft.get("commit_sha"), {})
        return Response(200, {"draft": updated})

    def _request_cleanup(self, identity: Identity, body: bytes) -> Response:
        require_permission(identity, "request_cleanup")
        payload = self._json_body(body)
        draft_id = _require_string(payload.get("draft_id"), "draft_id", maximum=80)
        draft = self._draft(draft_id)
        reason = _optional_string(payload.get("reason"), "reason", maximum=500)
        now = utc_timestamp(self.config.clock)
        request_id = uuid.uuid4().hex
        request = {
            "id": request_id,
            "draft_id": draft_id,
            "reason": reason,
            "status": "pending",
            "requested_by": identity.email,
            "requested_by_role": identity.role,
            "requested_at": now,
            "approved_by": None,
            "approved_at": None,
            "source_revision": self.config.source_revision,
            "commit_sha": draft.get("commit_sha"),
        }
        stored = self.cleanups.create(request)
        self._record(
            identity,
            "cleanup_requested",
            request_id,
            draft.get("commit_sha"),
            {"draft_id": draft_id},
        )
        return Response(202, {"cleanup": stored})

    def _approve_cleanup(self, identity: Identity, request_id: str, body: bytes) -> Response:
        require_permission(identity, "approve_cleanup")
        if not DRAFT_ID_RE.fullmatch(request_id):
            raise ApiError("Cleanup request identifier is invalid.")
        request = self.cleanups.get(request_id)
        if request is None:
            raise NotFoundError("Cleanup request not found.")
        if request["status"] != "pending":
            raise ConflictError("This cleanup request is not pending.")
        if request["requested_by"] == identity.email:
            raise ForbiddenError("Self-approval is not permitted for destructive actions.")
        self._json_body(body, allow_empty=True)
        now = utc_timestamp(self.config.clock)
        updated = self.cleanups.update(
            request_id,
            {
                "status": "approved",
                "approved_by": identity.email,
                "approved_at": now,
            },
        )
        self._record(
            identity,
            "cleanup_approved",
            request_id,
            request.get("commit_sha"),
            {"draft_id": request["draft_id"]},
        )
        return Response(200, {"cleanup": updated})

    def _gallery_service(self) -> GalleryService:
        if self.gallery is None:
            raise GalleryDisabledError("Gallery media storage is not configured.")
        return self.gallery

    def _read_gallery(self, identity: Identity, event_id: str) -> Response:
        require_permission(identity, "read_gallery")
        service = self._gallery_service()
        return Response(200, {"gallery": service.current_manifest(event_id)})

    def _create_gallery_replacement(self, identity: Identity, body: bytes) -> Response:
        require_permission(identity, "request_gallery_replacement")
        service = self._gallery_service()
        max_body = max(2_000_000, int(self.config.gallery_max_total_bytes * 4 / 3) + 200_000)
        payload = self._json_body(body, max_bytes=max_body)
        event_id = _require_string(payload.get("event_id"), "event_id", maximum=80)
        images_value = payload.get("images")
        if not isinstance(images_value, list):
            raise GalleryValidationError("images must be a list.")
        images = []
        for raw in images_value:
            if not isinstance(raw, dict):
                raise GalleryValidationError("Each replacement image must be an object.")
            item = dict(raw)
            if "data_base64" in item:
                item["data"] = item.pop("data_base64")
            images.append(item)
        expected_manifest_sha = _optional_string(
            payload.get("expected_manifest_hash")
            or payload.get("expected_manifest_sha256"),
            "expected_manifest_hash",
            maximum=128,
        )
        source_commit_sha = _optional_string(
            payload.get("source_commit_sha") or self.config.source_revision,
            "source_commit_sha",
            maximum=200,
        )
        if not expected_manifest_sha or not source_commit_sha:
            raise RevisionConflictError(
                "source_commit_sha and expected_manifest_hash are required."
            )
        request = service.create_replacement(
            identity.email,
            identity.role,
            event_id,
            images=images,
            expected_image_count=payload.get("expected_image_count"),
            expected_manifest_sha256=expected_manifest_sha,
            source_revision=source_commit_sha,
            expected_source_revision=source_commit_sha,
            poster=payload.get("poster"),
        )
        return Response(201, {"replacement": request})

    def _approve_gallery_replacement(self, identity: Identity, request_id: str, body: bytes) -> Response:
        require_permission(identity, "approve_gallery_replacement")
        service = self._gallery_service()
        payload = self._json_body(body, allow_empty=True)
        raw_event_id = payload.get("event_id")
        event_id = (
            service.event_for_request(request_id)
            if raw_event_id is None
            else _require_string(raw_event_id, "event_id", maximum=80)
        )
        request = service.approve_replacement(identity.email, identity.role, event_id, request_id)
        return Response(200, {"replacement": request})

    def _publish_gallery_replacement(self, identity: Identity, request_id: str, body: bytes) -> Response:
        require_permission(identity, "publish_gallery")
        service = self._gallery_service()
        payload = self._json_body(body, allow_empty=True)
        raw_event_id = payload.get("event_id")
        event_id = (
            service.event_for_request(request_id)
            if raw_event_id is None
            else _require_string(raw_event_id, "event_id", maximum=80)
        )
        result = service.publish_replacement(
            identity.email,
            identity.role,
            event_id,
            request_id,
            source_revision=self.config.source_revision,
        )
        from .public_gallery import build_public_gallery_update

        try:
            events_payload = json.loads(
                (PROJECT_ROOT / "src" / "data" / "events.json").read_text(encoding="utf-8")
            )
            version_files = {
                item["image"]: service.storage.read_version_file(
                    event_id, result["version"], item["image"]
                )
                for item in result["manifest"].get("gallery", [])
            }
            public = build_public_gallery_update(
                events_payload,
                event_id,
                result["manifest"],
                lambda relative: version_files[relative],
                request_id=request_id,
                source_commit_sha=self.config.source_revision,
            )
        except GalleryValidationError as exc:
            pr_record = {
                "request_id": request_id,
                "event_id": event_id,
                "status": "public_update_not_prepared",
                "reason": str(exc),
            }
            self.gallery_prs.save(request_id, pr_record)
            result["approved_public_update"] = pr_record
            return Response(200, result)

        pr_record = {
            "request_id": request_id,
            "event_id": event_id,
            "manifest_sha256": public["manifest_sha256"],
            "source_commit_sha": public["source_commit_sha"],
            "files": sorted(public["files"]),
            "file_sha256": public["file_sha256"],
            "status": "pr_not_configured",
        }
        if self.github is not None and hasattr(self.github, "create_gallery_pr"):
            pr = self.github.create_gallery_pr(public)
            pr_record.update(
                {
                    "status": "pr_created",
                    "pr_number": pr.pr_number,
                    "pr_url": pr.pr_url,
                    "branch": pr.branch,
                }
            )
        self.gallery_prs.save(request_id, pr_record)
        result["approved_public_update"] = pr_record
        self._record(
            identity, "gallery_public_pr_recorded", request_id, None,
            {"status": pr_record["status"], "manifest_sha256": public["manifest_sha256"]},
        )
        return Response(200, result)

    def _gallery_preview(self, identity: Identity, request_id: str) -> Response:
        require_permission(identity, "read_gallery")
        service = self._gallery_service()
        if not DRAFT_ID_RE.fullmatch(request_id):
            raise ApiError("request_id is invalid.")
        event_id = service.event_for_request(request_id)
        request = service.storage.load_request(event_id, request_id)
        if (
            identity.role not in {"content_approver", "administrator"}
            and request.get("requested_by") != identity.email
        ):
            raise ForbiddenError("You cannot read this private gallery request.")
        rows = []
        for item in request.get("preview", {}).get("manifest", {}).get("gallery", []):
            data = service.storage.read_staging_file(request_id, item["image"])
            import base64
            rows.append(
                {
                    **item,
                    "data_uri": "data:" + str(item.get("mime") or "image/png") + ";base64," + base64.b64encode(data).decode("ascii"),
                }
            )
        html = self.templates.get_template("gallery_preview.html").render(
            identity=identity, request=request, images=rows
        )
        return self._html(200, html)

    def _rollback_gallery(self, identity: Identity, body: bytes) -> Response:
        require_permission(identity, "rollback_gallery")
        service = self._gallery_service()
        payload = self._json_body(body)
        event_id = _require_string(payload.get("event_id"), "event_id", maximum=80)
        target_version = _optional_string(payload.get("target_version"), "target_version", maximum=80)
        expected_manifest_sha = _optional_string(
            payload.get("expected_manifest_sha256"), "expected_manifest_sha256", maximum=128
        )
        result = service.rollback(
            identity.email,
            identity.role,
            event_id,
            target_version=target_version,
            expected_manifest_sha256=expected_manifest_sha,
            source_revision=self.config.source_revision,
        )
        return Response(200, {"rollback": result})

    def _preview_gallery_cleanup(self, identity: Identity, body: bytes) -> Response:
        require_permission(identity, "request_gallery_cleanup")
        if self.gallery is None:
            raise CleanupDisabledError("Destructive cleanup is disabled because private backup storage is not configured.")
        payload = self._json_body(body)
        event_id = _require_string(payload.get("event_id"), "event_id", maximum=80)
        backup_id = _require_string(payload.get("backup_id"), "backup_id", maximum=80)
        preview = self.gallery.cleanup_preview(event_id, backup_id)
        return Response(200, {"preview": preview})

    def _request_gallery_cleanup(self, identity: Identity, body: bytes) -> Response:
        require_permission(identity, "request_gallery_cleanup")
        if self.gallery is None:
            raise CleanupDisabledError("Destructive cleanup is disabled because private backup storage is not configured.")
        payload = self._json_body(body)
        event_id = _require_string(payload.get("event_id"), "event_id", maximum=80)
        backup_id = _require_string(payload.get("backup_id"), "backup_id", maximum=80)
        reason = _optional_string(payload.get("reason"), "reason", maximum=500)
        request = self.gallery.request_cleanup(
            identity.email,
            identity.role,
            event_id,
            backup_id,
            reason=reason,
            source_revision=self.config.source_revision,
        )
        return Response(202, {"cleanup": request})

    def _approve_gallery_cleanup(self, identity: Identity, request_id: str, body: bytes) -> Response:
        require_permission(identity, "approve_gallery_cleanup")
        if self.gallery is None:
            raise CleanupDisabledError("Destructive cleanup is disabled because private backup storage is not configured.")
        self._json_body(body, allow_empty=True)
        request = self.gallery.approve_cleanup(
            identity.email,
            identity.role,
            request_id,
            source_revision=self.config.source_revision,
        )
        return Response(200, {"cleanup": request})

    def _draft(self, draft_id: str) -> dict[str, Any]:
        if not DRAFT_ID_RE.fullmatch(draft_id):
            raise ApiError("draft_id is invalid.")
        draft = self.drafts.get(draft_id)
        if draft is None:
            raise NotFoundError("Draft not found.")
        return draft

    def _is_allowed_submitter(self, identity: Identity, payload: Mapping[str, Any]) -> bool:
        for protected in PROTECTED_DRAFT_FIELDS:
            if protected in payload:
                payload.pop(protected, None)
        return True

    def _record(
        self,
        identity: Identity,
        action: str,
        target: str,
        commit_sha: str | None,
        metadata: Mapping[str, Any],
    ) -> AuditEntry:
        return self.audit.append(
            actor=identity.email,
            role=identity.role,
            source_revision=self.config.source_revision,
            action=action,
            target=target,
            commit_sha=commit_sha,
            metadata=metadata,
        )

    def _json_body(
        self,
        body: bytes,
        *,
        allow_empty: bool = False,
        max_bytes: int = 1_000_000,
    ) -> dict[str, Any]:
        if not body:
            if allow_empty:
                return {}
            raise ApiError("A JSON request body is required.")
        if len(body) > max_bytes:
            raise ApiError("The request body is too large.")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError("The request body must be valid JSON.") from exc
        if not isinstance(payload, dict):
            raise ApiError("The request body must be a JSON object.")
        return payload

    def _error(self, status: int, code: str, message: str) -> Response:
        return Response(status, {"error": {"code": code, "message": message}})
