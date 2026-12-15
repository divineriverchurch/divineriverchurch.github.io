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
}


def require_permission(identity: Identity, permission: str) -> None:
    allowed = PERMISSIONS.get(permission, frozenset())
    if identity.role not in allowed:
        raise ForbiddenError("Your role is not permitted to perform this action.")
