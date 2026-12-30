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
from .canonical_updates import (
    TARGET_ID_FIELDS,
    TARGET_TYPES,
    CanonicalUpdateError,
    normalize_target_type,
)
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
PUBLICATION_BLOCKING_STATUSES = frozenset(
    {"pr_pending", "pr_created", "pr_merged", "failed", "stale"}
)
PUBLICATION_PENDING_STATUSES = frozenset(
    {"pr_pending", "pr_created", "pr_merged", "deployment_verified", "publication_pending"}
)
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


def _payload_revision(payload: Mapping[str, Any], draft: Mapping[str, Any]) -> int | None:
    raw = payload.get("expected_revision")
    if raw is None:
        raw = payload.get("revision")
    if raw is None:
        return draft.get("revision")
    if isinstance(raw, bool):
        raise ApiError("expected_revision is invalid.")
    try:
        expected = int(raw)
    except (TypeError, ValueError) as exc:
        raise ApiError("expected_revision is invalid.") from exc
    current = draft.get("revision")
    if current is None or expected != int(current):
        raise ConflictError("The draft changed since it was loaded; reload and retry.")
    return expected


def _load_canonical_catalogue() -> dict[str, list[dict[str, Any]]]:
    def load(name: str, key: str) -> list[dict[str, Any]]:
        try:
            data = json.loads((PROJECT_ROOT / "src" / "data" / name).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        items = data.get(key) if isinstance(data, dict) else None
        if not isinstance(items, list):
            return []
        return [
            {
                "id": item.get("id") or item.get("event_id"),
                "title": item.get("title") or item.get("name") or "",
                "published": bool(item.get("published")),
                "date": item.get("date"),
                "day": item.get("day"),
                "start_time": item.get("start_time"),
                "end_time": item.get("end_time"),
            }
            for item in items
            if isinstance(item, dict) and isinstance(item.get("id") or item.get("event_id"), str)
        ]

    videos = load("event_videos.json", "videos")
    for item in videos:
        item["title"] = item.get("title") or "Recording"
    return {
        "events": load("events.json", "events"),
        "programmes": load("programmes.json", "programmes"),
        "recordings": videos,
    }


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

    def update(
        self,
        draft_id: str,
        changes: Mapping[str, Any],
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            draft = self._drafts.get(draft_id)
            if draft is None:
                raise NotFoundError("Draft not found.")
            revision = int(draft.get("revision", 1))
            if expected_revision is not None and revision != expected_revision:
                raise ConflictError("The draft changed since it was loaded; reload and retry.")
            draft.update(copy.deepcopy(dict(changes)))
            revision += 1
            draft["revision"] = revision
            return copy.deepcopy(draft)

    def attach_pr(self, draft_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            draft = self._drafts.get(draft_id)
            if draft is None:
                raise NotFoundError("Draft not found.")
            draft.update(copy.deepcopy(dict(values)))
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
        self._gallery_publish_lock = threading.Lock()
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
        if method == "GET" and route == "/admin/gallery/publications":
            require_permission(identity, "read_gallery")
            return Response(200, {"publications": self.gallery_prs.list_all()})
        match = re.fullmatch(r"/admin/gallery/publications/([A-Za-z0-9_-]+)", route)
        if method == "GET" and match:
            return self._get_gallery_publication(identity, match.group(1))
        match = re.fullmatch(r"/admin/gallery/replacements/([A-Za-z0-9_-]+)/verify-publication", route)
        if method == "POST" and match:
            return self._verify_gallery_publication(identity, match.group(1), body)
        match = re.fullmatch(r"/admin/gallery/publications/([A-Za-z0-9_-]+)/verify", route)
        if method == "POST" and match:
            return self._verify_gallery_publication(identity, match.group(1), body)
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
            catalogue=_load_canonical_catalogue(),
            source_commit_sha=self.config.source_revision,
            gallery_publications=self.gallery_prs.list_all()[:100],
            gallery_max_file_bytes=self.config.gallery_max_file_bytes,
            gallery_max_total_bytes=self.config.gallery_max_total_bytes,
        )
        return self._html(200, html)

    def _staff_draft(self, identity: Identity, draft_id: str) -> Response:
        require_permission(identity, "read_drafts")
        draft = self._draft(draft_id)
        if not self._can_read_draft(identity, draft):
            raise ForbiddenError("You cannot read this private draft.")
        can_approve = (
            identity.role in {"content_approver", "administrator"}
            and not _same_actor(draft.get("created_by"), identity.email)
            and draft.get("status") == "preview_requested"
        )
        can_request_preview = (
            _same_actor(draft.get("created_by"), identity.email)
            and draft.get("status") in {"draft", "rejected", "preview_requested"}
        )
        pr_failed = draft.get("status") == "approved" and not draft.get("branch")
        html = self.templates.get_template("staff_draft.html").render(
            identity=identity,
            draft=draft,
            csrf_token=self.csrf.issue(identity),
            can_approve=can_approve,
            can_request_preview=can_request_preview,
            pr_failed=pr_failed,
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
        try:
            target_type = normalize_target_type(
                payload.get("target_type") or payload.get("kind") or payload.get("draft_type")
            )
        except CanonicalUpdateError as exc:
            raise ApiError(str(exc)) from exc
        raw_target_id = None
        if target_type:
            id_field = TARGET_ID_FIELDS[target_type]
            raw_target_id = (
                payload.get(id_field)
                or payload.get("target_id")
                or payload.get("event_id")
            )
        else:
            raw_target_id = payload.get("event_id")
        event_id = _require_string(raw_target_id, "event_id", maximum=80)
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
        if target_type == "recording":
            for url_key in ("url", "youtube_url"):
                top_level = _optional_string(payload.get(url_key), url_key, maximum=500)
                if top_level:
                    details.setdefault("url", top_level)
            raw_url = details.get("url") or details.get("youtube_url")
            if not raw_url:
                links = payload.get("video_links")
                if isinstance(links, list) and links:
                    raw_url = links[0]
            if not isinstance(raw_url, str) or not raw_url.strip():
                raise ApiError("A recording requires a YouTube URL.")
            try:
                youtube_video_id(raw_url.strip())
            except EventVideoError as exc:
                raise ApiError("Every video link must be a valid YouTube URL.") from exc
            details["url"] = raw_url.strip()
        video_links = _validate_video_links(payload.get("video_links"))
        media_requests = _validate_media_requests(payload.get("media_requests"))
        request_id = normalize_request_id(
            _optional_string(payload.get("request_id"), "request_id", maximum=120)
        )
        actor_identity = normalize_actor_identity(identity.email)
        operation = normalize_operation(DEFAULT_OPERATION)
        normalized_fields: dict[str, Any] = {
            "event_id": event_id,
            "title": title,
            "change_type": change_type,
            "details": details,
            "video_links": video_links,
            "media_requests": media_requests,
        }
        if target_type:
            normalized_fields["target_type"] = target_type
            normalized_fields["target_id"] = event_id
            normalized_fields[TARGET_ID_FIELDS[target_type]] = event_id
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
        if draft["status"] not in {"draft", "rejected", "preview_requested"}:
            raise ConflictError("This draft is not in a previewable state.")
        expected_revision = _payload_revision(payload, draft)
        now = utc_timestamp(self.config.clock)
        updated = self.drafts.update(
            draft_id,
            {
                "status": "preview_requested",
                "approval_status": "pending",
                "rejection_reason": None,
                "updated_at": now,
                "preview_requested_by": identity.email,
                "preview_requested_at": now,
            },
            expected_revision=expected_revision,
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
        expected_revision = _payload_revision(payload, draft)
        now = utc_timestamp(self.config.clock)
        approved_revision = int(draft.get("revision", 1)) + 1
        approved_hash = public_payload_sha256(draft)
        updated = self.drafts.update(
            draft_id,
            {
                "status": "approved",
                "approval_status": "approved",
                "approved_by": identity.email,
                "approved_by_role": identity.role,
                "approved_at": now,
                "approved_revision": approved_revision,
                "approved_content_sha256": approved_hash,
                "updated_at": now,
            },
            expected_revision=expected_revision,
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
        expected_revision = _payload_revision(payload, draft)
        reason = _optional_string(
            payload.get("reason") or payload.get("note") or payload.get("review_note"),
            "reason",
            maximum=500,
        )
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
            expected_revision=expected_revision,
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
        return Response(
            200,
            {
                "gallery": service.current_manifest(event_id),
                "source_commit_sha": self.config.source_revision,
                "limits": {
                    "max_file_bytes": self.config.gallery_max_file_bytes,
                    "max_total_bytes": self.config.gallery_max_total_bytes,
                    "max_dimension": self.config.gallery_max_dimension,
                },
            },
        )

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
        preview = request.get("preview") if isinstance(request.get("preview"), Mapping) else {}
        preview_manifest = preview.get("manifest") if isinstance(preview.get("manifest"), Mapping) else None
        try:
            prior_manifest = service.current_manifest(event_id).get("manifest")
        except GalleryError:
            prior_manifest = None
        self.gallery_prs.save(
            request["id"],
            {
                "request_id": request["id"],
                "event_id": event_id,
                "publication_status": "staged",
                "status": "staged",
                "source_commit_sha": request.get("source_revision"),
                "backup_id": request.get("backup_id"),
                "prior_manifest_sha256": request.get("current_manifest_sha256"),
                "prior_manifest": prior_manifest,
                "approved_manifest_sha256": preview.get("manifest_sha256"),
                "approved_manifest": preview_manifest,
                "requested_by": request.get("requested_by"),
                "created_at": request.get("created_at"),
                "updated_at": request.get("updated_at"),
            },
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
        existing = self.gallery_prs.get(request_id) or {
            "request_id": request_id,
            "event_id": event_id,
            "source_commit_sha": request.get("source_revision"),
            "backup_id": request.get("backup_id"),
            "prior_manifest_sha256": request.get("current_manifest_sha256"),
        }
        preview = request.get("preview") if isinstance(request.get("preview"), Mapping) else {}
        preview_manifest = preview.get("manifest") if isinstance(preview.get("manifest"), Mapping) else None
        existing.update(
            {
                "request_id": request_id,
                "event_id": event_id,
                "publication_status": "approved",
                "status": "approved",
                "source_commit_sha": request.get("source_revision"),
                "backup_id": request.get("backup_id"),
                "approved_manifest_sha256": preview.get("manifest_sha256"),
                "approved_manifest": preview_manifest,
                "approved_by": request.get("approved_by"),
                "approved_at": request.get("approved_at"),
                "updated_at": request.get("updated_at"),
            }
        )
        self.gallery_prs.save(request_id, existing)
        return Response(200, {"replacement": request})

    def _publication_error(self, message: str, code: str) -> GalleryError:
        return GalleryError(message, status=409, code=code)

    def _existing_publication_response(
        self,
        service: GalleryService,
        event_id: str,
        request_id: str,
        record: Mapping[str, Any],
    ) -> Response:
        request = service.storage.load_request(event_id, request_id)
        version = (
            record.get("published_version")
            or record.get("pending_version")
            or record.get("version")
        )
        manifest = record.get("manifest")
        if isinstance(manifest, dict):
            manifest = copy.deepcopy(manifest)
        elif isinstance(version, str) and version:
            try:
                manifest = service.storage.load_manifest(event_id, version)
            except GalleryError:
                manifest = None
        publication_status = record.get("publication_status") or record.get("status")
        result = {
            "request": request,
            "version": version,
            "rollback_version": record.get("rollback_version"),
            "manifest": manifest,
            "manifest_sha256": record.get("manifest_sha256"),
            "backup_id": record.get("backup_id"),
            "approved_public_update": copy.deepcopy(dict(record)),
            "publication_status": publication_status,
            "public_site_updated": publication_status
            in {"deployment_verified", "pr_not_configured", "public_update_not_prepared"},
        }
        if publication_status in {"pr_created", "pr_merged", "publication_pending"}:
            result["publication_pending"] = True
        return Response(200, result)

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
        with self._gallery_publish_lock:
            return self._publish_gallery_replacement_locked(
                identity, service, event_id, request_id
            )

    def _publish_gallery_replacement_locked(
        self,
        identity: Identity,
        service: GalleryService,
        event_id: str,
        request_id: str,
    ) -> Response:
        from .public_gallery import build_public_gallery_update

        existing = self.gallery_prs.get(request_id)
        if existing is not None:
            publication_status = existing.get("publication_status") or existing.get("status")
            if publication_status in {"pr_created", "pr_merged", "deployment_verified", "publication_pending"}:
                return self._existing_publication_response(service, event_id, request_id, existing)
            if self.github is None or not hasattr(self.github, "create_gallery_pr"):
                if publication_status in {"pr_not_configured", "public_update_not_prepared"}:
                    return self._existing_publication_response(service, event_id, request_id, existing)
            elif publication_status == "failed" and existing.get("retryable") is False:
                raise self._publication_error(
                    "The approved public update hit a non-resumable conflict and needs manual recovery.",
                    str(existing.get("error_code") or "publication_conflict"),
                )
            elif publication_status in {"pr_pending", "failed"}:
                try:
                    current_request = service.storage.load_request(event_id, request_id)
                except GalleryError:
                    current_request = None
                if current_request and current_request.get("status") == "publication_pending":
                    version = current_request.get("pending_version")
                    manifest = None
                    if isinstance(version, str) and version:
                        try:
                            manifest = service.storage.load_manifest(event_id, version)
                        except GalleryError:
                            manifest = None
                    existing.update(
                        {
                            "publication_status": "pr_created",
                            "status": "pr_created",
                            "pending_version": version,
                            "version": version,
                            "published_version": None,
                            "manifest_sha256": current_request.get("pending_manifest_sha256"),
                            "pending_manifest_sha256": current_request.get("pending_manifest_sha256"),
                            "manifest": manifest,
                        }
                    )
                    recovered = self.gallery_prs.save(request_id, existing)
                    return self._existing_publication_response(service, event_id, request_id, recovered)

        if self.github is not None and hasattr(self.github, "create_gallery_pr"):
            try:
                prepared = service.prepare_publication(
                    event_id,
                    request_id,
                    source_revision=self.config.source_revision,
                )
            except RevisionConflictError as exc:
                base_record = self.gallery_prs.get(request_id) or {
                    "request_id": request_id,
                    "event_id": event_id,
                }
                base_record.update(
                    {
                        "publication_status": "stale",
                        "status": "stale",
                        "source_commit_sha": self.config.source_revision,
                        "failed_step": "prepare",
                        "error_code": "stale_source",
                        "retryable": False,
                        "last_error": str(exc),
                        "updated_at": utc_timestamp(self.config.clock),
                    }
                )
                self.gallery_prs.save(request_id, base_record)
                raise
            events_payload = json.loads(
                (PROJECT_ROOT / "src" / "data" / "events.json").read_text(encoding="utf-8")
            )
            try:
                public = build_public_gallery_update(
                    events_payload,
                    event_id,
                    prepared["manifest"],
                    lambda relative: prepared["files"][relative],
                    request_id=request_id,
                    source_commit_sha=self.config.source_revision,
                )
            except GalleryValidationError as exc:
                failed_record = self.gallery_prs.get(request_id) or {
                    "request_id": request_id,
                    "event_id": event_id,
                }
                failed_record.update(
                    {
                        "publication_status": "failed",
                        "status": "failed",
                        "source_commit_sha": self.config.source_revision,
                        "failed_step": "validate_public",
                        "error_code": "invalid_payload",
                        "retryable": False,
                        "last_error": str(exc),
                        "updated_at": utc_timestamp(self.config.clock),
                    }
                )
                self.gallery_prs.save(request_id, failed_record)
                raise

            base_record = self.gallery_prs.get(request_id) or {
                "request_id": request_id,
                "event_id": event_id,
            }
            base_record.update(
                {
                    "request_id": request_id,
                    "event_id": event_id,
                    "publication_status": "pr_pending",
                    "status": "pr_pending",
                    "source_commit_sha": public["source_commit_sha"],
                    "manifest_sha256": public["manifest_sha256"],
                    "files": sorted(public["files"]),
                    "file_sha256": public["file_sha256"],
                    "failed_step": None,
                    "error_code": None,
                    "retryable": None,
                    "last_error": None,
                    "updated_at": utc_timestamp(self.config.clock),
                }
            )
            self.gallery_prs.save(request_id, base_record)
            try:
                pr = self.github.create_gallery_pr(public)
            except GitHubAppError as exc:
                failed = self.gallery_prs.get(request_id) or base_record
                failed_status = "stale" if exc.code == "stale_source" else "failed"
                failed.update(
                    {
                        "publication_status": failed_status,
                        "status": failed_status,
                        "failed_step": exc.step,
                        "error_code": exc.code,
                        "retryable": exc.retryable,
                        "last_error": str(exc),
                        "updated_at": utc_timestamp(self.config.clock),
                    }
                )
                saved = self.gallery_prs.save(request_id, failed)
                self._record(
                    identity,
                    "gallery_public_pr_failed",
                    request_id,
                    None,
                    {
                        "event_id": event_id,
                        "publication_status": failed_status,
                        "error_code": exc.code,
                        "failed_step": exc.step,
                        "retryable": exc.retryable,
                        "manifest_sha256": public["manifest_sha256"],
                    },
                )
                if exc.code == "stale_source":
                    raise RevisionConflictError("The source commit changed before publication; reload and retry.") from exc
                if not exc.retryable and exc.code in {"publication_conflict", "blob_sha_conflict"}:
                    raise self._publication_error(
                        "The approved public update conflicts with existing branch content and needs manual recovery.",
                        exc.code,
                    ) from exc
                if not exc.retryable:
                    raise self._publication_error(
                        "The approved public update could not be resumed safely and needs manual recovery.",
                        exc.code,
                    ) from exc
                raise GitHubAppError(
                    "The approved gallery pull request could not be created.",
                    code=exc.code,
                    retryable=True,
                    step=exc.step,
                ) from exc
            except Exception as exc:
                failed = self.gallery_prs.get(request_id) or base_record
                failed.update(
                    {
                        "publication_status": "failed",
                        "status": "failed",
                        "failed_step": "pull_request",
                        "error_code": "github_error",
                        "retryable": True,
                        "last_error": "GitHub request failed.",
                        "updated_at": utc_timestamp(self.config.clock),
                    }
                )
                self.gallery_prs.save(request_id, failed)
                raise GitHubAppError(
                    "The approved gallery pull request could not be created.",
                    code="github_error",
                    retryable=True,
                    step="pull_request",
                ) from exc

            pr_state = {
                "pr_number": pr.pr_number,
                "pr_url": pr.pr_url,
                "branch": pr.branch,
                "update_branch": pr.branch,
                "commit_sha": pr.commit_sha,
                "pr_state": pr.state,
                "pr_draft": pr.draft,
                "pr_merged": pr.merged,
                "resumed": pr.resumed,
                "file_sha256": dict(pr.file_sha256 or public["file_sha256"]),
                "blob_sha256": dict(pr.blob_sha256 or {}),
                "uploaded_files": list(pr.uploaded_files or ()),
                "updated_at": utc_timestamp(self.config.clock),
            }
            pending = self.gallery_prs.get(request_id) or base_record
            pending.update(pr_state)
            pending["last_error"] = None
            pending["error_code"] = None
            pending["failed_step"] = None
            pending["retryable"] = None
            self.gallery_prs.save(request_id, pending)

            try:
                result = service.publish_replacement(
                    identity.email,
                    identity.role,
                    event_id,
                    request_id,
                    source_revision=self.config.source_revision,
                    defer_activation=True,
                )
            except Exception as exc:
                failed = self.gallery_prs.get(request_id) or pending
                failed.update(
                    {
                        "publication_status": "failed",
                        "status": "failed",
                        "failed_step": "local_staging",
                        "error_code": "local_staging_failed",
                        "retryable": True,
                        "last_error": "Local publication staging failed.",
                        "updated_at": utc_timestamp(self.config.clock),
                    }
                )
                self.gallery_prs.save(request_id, failed)
                raise GalleryError(
                    "The approved gallery publication could not be staged locally.",
                    status=500,
                    code="publication_staging_failed",
                ) from exc

            final_status = "pr_merged" if pr.merged else "pr_created"
            record = self.gallery_prs.get(request_id) or pending
            record.update(
                {
                    "request_id": request_id,
                    "event_id": event_id,
                    "publication_status": final_status,
                    "status": final_status,
                    "source_commit_sha": public["source_commit_sha"],
                    "manifest_sha256": public["manifest_sha256"],
                    "files": sorted(public["files"]),
                    "file_sha256": dict(pr.file_sha256 or public["file_sha256"]),
                    "pending_version": result["version"],
                    "version": result["version"],
                    "pending_manifest_sha256": public["manifest_sha256"],
                    "published_version": None,
                    "rollback_version": result.get("rollback_version"),
                    "manifest": result["manifest"],
                    "backup_id": result.get("backup_id"),
                    "updated_at": utc_timestamp(self.config.clock),
                }
            )
            record = self.gallery_prs.save(request_id, record)
            result["approved_public_update"] = record
            result["publication_status"] = final_status
            result["public_site_updated"] = False
            result["publication_pending"] = True
            self._record(
                identity,
                "gallery_public_pr_recorded",
                request_id,
                pr.commit_sha,
                {
                    "status": final_status,
                    "manifest_sha256": public["manifest_sha256"],
                    "pr_number": pr.pr_number,
                    "pr_url": pr.pr_url,
                    "branch": pr.branch,
                    "commit_sha": pr.commit_sha,
                    "resumed": pr.resumed,
                    "pending_version": result["version"],
                },
            )
            return Response(200, result)

        result = service.publish_replacement(
            identity.email,
            identity.role,
            event_id,
            request_id,
            source_revision=self.config.source_revision,
        )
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
            failed = self.gallery_prs.get(request_id) or {
                "request_id": request_id,
                "event_id": event_id,
            }
            pr_record = {
                **failed,
                "request_id": request_id,
                "event_id": event_id,
                "status": "public_update_not_prepared",
                "publication_status": "public_update_not_prepared",
                "reason": str(exc),
                "version": result["version"],
                "published_version": result["version"],
                "rollback_version": result.get("rollback_version"),
                "manifest": result["manifest"],
                "backup_id": result.get("backup_id"),
                "updated_at": utc_timestamp(self.config.clock),
            }
            self.gallery_prs.save(request_id, pr_record)
            result["approved_public_update"] = pr_record
            result["publication_status"] = "public_update_not_prepared"
            return Response(200, result)

        pr_record = {
            **(self.gallery_prs.get(request_id) or {}),
            "request_id": request_id,
            "event_id": event_id,
            "manifest_sha256": public["manifest_sha256"],
            "source_commit_sha": public["source_commit_sha"],
            "files": sorted(public["files"]),
            "file_sha256": public["file_sha256"],
            "publication_status": "pr_not_configured",
            "status": "pr_not_configured",
            "version": result["version"],
            "published_version": result["version"],
            "rollback_version": result.get("rollback_version"),
            "manifest": result["manifest"],
            "backup_id": result.get("backup_id"),
            "updated_at": utc_timestamp(self.config.clock),
        }
        pr_record = self.gallery_prs.save(request_id, pr_record)
        result["approved_public_update"] = pr_record
        result["publication_status"] = "pr_not_configured"
        result["public_site_updated"] = True
        self._record(
            identity, "gallery_public_pr_recorded", request_id, None,
            {"status": pr_record["status"], "manifest_sha256": public["manifest_sha256"]},
        )
        return Response(200, result)

    def _get_gallery_publication(self, identity: Identity, request_id: str) -> Response:
        require_permission(identity, "read_gallery")
        if not DRAFT_ID_RE.fullmatch(request_id):
            raise ApiError("publication identifier is invalid.")
        record = self.gallery_prs.get(request_id)
        if record is None:
            raise NotFoundError("Gallery publication was not found.")
        return Response(
            200,
            {
                "publication": record,
                "publication_status": record.get("publication_status"),
            },
        )

    def _verify_gallery_publication(self, identity: Identity, request_id: str, body: bytes) -> Response:
        require_permission(identity, "rollback_gallery")
        service = self._gallery_service()
        if not DRAFT_ID_RE.fullmatch(request_id):
            raise ApiError("publication identifier is invalid.")
        payload = self._json_body(body)
        record = self.gallery_prs.get(request_id)
        if record is None:
            raise NotFoundError("Gallery publication was not found.")
        raw_event_id = payload.get("event_id")
        event_id = str(record.get("event_id") or "")
        if raw_event_id is not None:
            supplied_event_id = _require_string(raw_event_id, "event_id", maximum=80)
            if supplied_event_id != event_id:
                raise self._publication_error(
                    "The publication does not belong to the supplied event.",
                    "event_mismatch",
                )
        current_status = record.get("publication_status") or record.get("status")
        commit_sha = _optional_string(payload.get("commit_sha"), "commit_sha", maximum=200)
        if commit_sha and record.get("commit_sha") and commit_sha != record.get("commit_sha"):
            raise self._publication_error(
                "The verified commit SHA does not match the approved pull request commit.",
                "commit_mismatch",
            )
        if current_status == "deployment_verified":
            return Response(
                200,
                {
                    "publication": record,
                    "publication_status": "deployment_verified",
                    "activated": True,
                    "already_verified": True,
                    "version": record.get("published_version"),
                    "rollback_version": record.get("rollback_version"),
                    "manifest_sha256": record.get("manifest_sha256"),
                },
            )
        if current_status not in {"pr_created", "pr_merged", "publication_pending"}:
            raise self._publication_error(
                "This gallery publication is not awaiting deployment verification.",
                "invalid_publication_state",
            )
        if payload.get("pr_merged") is not True:
            raise self._publication_error(
                "The approved gallery pull request must be merged before verification.",
                "verification_incomplete",
            )
        ci_status = payload.get("ci_status")
        ci_status_value = ci_status.strip().lower() if isinstance(ci_status, str) else ""
        now = utc_timestamp(self.config.clock)
        if payload.get("deployment_verified") is not True:
            merged_record = dict(record)
            merged_record.update(
                {
                    "pr_merged": True,
                    "publication_status": "pr_merged",
                    "status": "pr_merged",
                    "pr_merged_at": record.get("pr_merged_at") or now,
                    "ci_status": ci_status_value or record.get("ci_status"),
                    "updated_at": now,
                }
            )
            saved = self.gallery_prs.save(request_id, merged_record)
            self._record(
                identity,
                "gallery_public_pr_merged",
                request_id,
                record.get("commit_sha"),
                {
                    "event_id": event_id,
                    "publication_status": "pr_merged",
                    "ci_status": ci_status_value or None,
                    "manifest_sha256": record.get("manifest_sha256"),
                },
            )
            return Response(
                200,
                {
                    "publication": saved,
                    "publication_status": "pr_merged",
                    "activated": False,
                },
            )
        if ci_status_value not in {"passed", "success"}:
            raise self._publication_error(
                "Deployment verification requires a passing CI status.",
                "verification_failed",
            )
        recorded_commit = record.get("commit_sha")
        if not commit_sha or not recorded_commit or commit_sha != recorded_commit:
            raise self._publication_error(
                "Deployment verification requires the exact merged pull request commit SHA.",
                "verification_failed",
            )
        activation = service.activate_publication(
            identity.email,
            identity.role,
            event_id,
            request_id,
            source_revision=self.config.source_revision,
            expected_manifest_sha256=record.get("manifest_sha256"),
        )
        verified = dict(record)
        verified.update(
            {
                "pr_merged": True,
                "pr_merged_at": record.get("pr_merged_at") or now,
                "ci_status": ci_status_value,
                "deployment_verified": True,
                "publication_status": "deployment_verified",
                "status": "deployment_verified",
                "published_version": activation["version"],
                "version": activation["version"],
                "rollback_version": activation.get("rollback_version"),
                "manifest_sha256": activation["manifest_sha256"],
                "manifest": activation["manifest"],
                "verified_by": identity.email,
                "verified_by_role": identity.role,
                "verified_at": now,
                "local_activated_at": now,
                "updated_at": now,
            }
        )
        saved = self.gallery_prs.save(request_id, verified)
        self._record(
            identity,
            "gallery_publication_verified",
            request_id,
            recorded_commit,
            {
                "event_id": event_id,
                "publication_status": "deployment_verified",
                "commit_sha": recorded_commit,
                "ci_status": ci_status_value,
                "manifest_sha256": activation["manifest_sha256"],
                "published_version": activation["version"],
                "rollback_version": activation.get("rollback_version"),
            },
        )
        return Response(
            200,
            {
                "publication": saved,
                "publication_status": "deployment_verified",
                "activated": True,
                "replacement": dict(activation["request"]),
                "version": activation["version"],
                "rollback_version": activation.get("rollback_version"),
                "manifest_sha256": activation["manifest_sha256"],
            },
        )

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
        publication = self.gallery_prs.get(request_id)
        html = self.templates.get_template("gallery_preview.html").render(
            identity=identity,
            request=request,
            images=rows,
            publication=publication,
            csrf_token=self.csrf.issue(identity),
            source_commit_sha=self.config.source_revision,
            can_approve=(
                identity.role in {"content_approver", "administrator"}
                and not _same_actor(request.get("requested_by"), identity.email)
            ),
            can_publish=identity.role in {"media_editor", "administrator", "developer"},
            can_verify=identity.role in {"administrator", "developer"},
            can_rollback=identity.role in {"administrator", "developer"},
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

    def _assert_no_pending_publication(self, event_id: str) -> None:
        blocking = [
            item
            for item in self.gallery_prs.list_for_event(event_id)
            if (item.get("publication_status") or item.get("status")) in PUBLICATION_BLOCKING_STATUSES
        ]
        if blocking:
            raise GalleryError(
                "Gallery cleanup is blocked while an approved public update is pending, failed, or stale.",
                status=409,
                code="cleanup_blocked",
            )

    def _preview_gallery_cleanup(self, identity: Identity, body: bytes) -> Response:
        require_permission(identity, "request_gallery_cleanup")
        if self.gallery is None:
            raise CleanupDisabledError("Destructive cleanup is disabled because private backup storage is not configured.")
        payload = self._json_body(body)
        event_id = _require_string(payload.get("event_id"), "event_id", maximum=80)
        backup_id = _require_string(payload.get("backup_id"), "backup_id", maximum=80)
        self._assert_no_pending_publication(event_id)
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
        self._assert_no_pending_publication(event_id)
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
        cleanup_record = self.gallery.storage.load_cleanup(request_id)
        self._assert_no_pending_publication(str(cleanup_record.get("event_id") or ""))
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
