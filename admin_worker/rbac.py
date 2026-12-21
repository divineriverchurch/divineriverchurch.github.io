from __future__ import annotations

from typing import Mapping

from .auth import ForbiddenError, Identity


PERMISSIONS: Mapping[str, frozenset[str]] = {
    "read_drafts": frozenset(
        {"media_editor", "content_approver", "administrator", "developer", "automation"}
    ),
    "submit_draft": frozenset({"media_editor", "administrator", "developer", "automation"}),
    "request_preview": frozenset(
        {"media_editor", "content_approver", "administrator", "developer"}
    ),
    "approve_content": frozenset({"content_approver", "administrator"}),
    "request_cleanup": frozenset({"administrator"}),
    "approve_cleanup": frozenset({"administrator"}),
    "modify_code": frozenset({"administrator", "developer"}),
    "read_gallery": frozenset(
        {"media_editor", "content_approver", "administrator", "developer", "automation"}
    ),
    "request_gallery_replacement": frozenset(
        {"media_editor", "administrator", "developer", "automation"}
    ),
    "approve_gallery_replacement": frozenset({"content_approver", "administrator"}),
    "publish_gallery": frozenset({"media_editor", "administrator", "developer"}),
    "rollback_gallery": frozenset({"administrator", "developer"}),
    "request_gallery_cleanup": frozenset({"administrator"}),
    "approve_gallery_cleanup": frozenset({"administrator"}),
}


def require_permission(identity: Identity, permission: str) -> None:
    allowed = PERMISSIONS.get(permission, frozenset())
    if identity.role not in allowed:
        raise ForbiddenError("Your role is not permitted to perform this action.")
