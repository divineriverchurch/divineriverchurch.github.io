from __future__ import annotations

import json
import threading
from typing import Any, Callable, Mapping

from .app import AdminAPI, Response
from .audit import AuditLog
from .auth import AdminConfig
from .github_app import GitHubAppAdapter

_API: AdminAPI | None = None
_API_LOCK = threading.Lock()


def build_api(config: AdminConfig, environ: Mapping[str, str] | None = None) -> AdminAPI:
    github = None
    if (
        config.github_app_id
        and config.github_installation_id
        and config.github_private_key
        and config.repository
    ):
        github = GitHubAppAdapter(
            app_id=config.github_app_id,
            installation_id=config.github_installation_id,
            private_key=config.github_private_key,
            repository=config.repository,
            base_branch=config.base_branch,
        )
    return AdminAPI(
        config,
        github=github,
        audit=AuditLog(config.audit_path, config.clock),
        environ=environ,
    )


def get_api() -> AdminAPI:
    global _API
    with _API_LOCK:
        if _API is None:
            _API = build_api(AdminConfig.from_env())
        return _API


def _headers(environ: Mapping[str, Any]) -> dict[str, str]:
    headers: dict[str, str] = {}
    mapping = {
        "HTTP_CF_ACCESS_JWT_ASSERTION": "Cf-Access-Jwt-Assertion",
        "HTTP_AUTHORIZATION": "Authorization",
        "HTTP_X_CSRF_TOKEN": "X-CSRF-Token",
        "HTTP_X_MOCK_EMAIL": "X-Mock-Email",
        "HTTP_ORIGIN": "Origin",
    }
    for source, target in mapping.items():
        value = environ.get(source)
        if isinstance(value, str):
            headers[target] = value
    return headers


def _response(start_response: Callable[..., Any], response: Response) -> list[bytes]:
    content_type = dict(response.headers).get("Content-Type", "")
    if content_type.startswith("text/html") and "html" in response.body:
        body = str(response.body["html"]).encode("utf-8")
    else:
        body = json.dumps(dict(response.body)).encode("utf-8")
    headers = {
        "Content-Type": content_type or "application/json; charset=utf-8",
        "Content-Length": str(len(body)),
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
    }
    headers.update(dict(response.headers))
    start_response(
        f"{response.status} {'OK' if response.status < 400 else 'Error'}",
        list(headers.items()),
    )
    return [body]


def application(environ: Mapping[str, Any], start_response: Callable[..., Any]) -> list[bytes]:
    try:
        api = get_api()
    except Exception:
        return _response(
            start_response,
            Response(500, {"error": {"code": "configuration_error", "message": "Admin unavailable."}}),
        )
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except (TypeError, ValueError):
        length = 0
    body = environ["wsgi.input"].read(length) if length > 0 else b""
    method = str(environ.get("REQUEST_METHOD", "GET"))
    path = str(environ.get("PATH_INFO", "/"))
    response = api.handle(method, path, _headers(environ), body, environ)
    return _response(start_response, response)
