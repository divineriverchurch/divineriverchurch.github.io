from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping, Protocol

import jwt

EMAIL_PATTERN = re.compile(
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
)
PROTECTED_BASE_BRANCHES = frozenset({"main", "master"})


class GitHubAppError(RuntimeError):
    pass


def redact_emails(value: Any) -> Any:
    """Recursively replace email addresses in committed GitHub payloads."""
    if isinstance(value, str):
        return EMAIL_PATTERN.sub("[redacted-email]", value)
    if isinstance(value, list):
        return [redact_emails(item) for item in value]
    if isinstance(value, dict):
        return {
            redact_emails(key): redact_emails(item)
            for key, item in value.items()
        }
    return value


@dataclass(frozen=True)
class GitHubPR:
    branch: str
    commit_sha: str
    pr_number: int
    pr_url: str


class GitHubTransport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]]: ...


class UrllibTransport:
    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        body = None
        request_headers = dict(headers)
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        request = urllib.request.Request(url, data=body, headers=request_headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                raw = response.read()
                data = json.loads(raw.decode("utf-8")) if raw else {}
                return response.status, data
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                data = json.loads(raw.decode("utf-8")) if raw else {}
            except json.JSONDecodeError:
                data = {"message": raw.decode("utf-8", errors="replace")}
            return exc.code, data
        except urllib.error.URLError as exc:
            raise GitHubAppError("GitHub API is unavailable.") from exc


class GitHubAppAdapter:
    def __init__(
        self,
        *,
        app_id: str,
        installation_id: str,
        private_key: str,
        repository: str,
        base_branch: str = "joels-branch",
        api_base: str = "https://api.github.com",
        transport: GitHubTransport | None = None,
    ) -> None:
        if not app_id or not installation_id or not private_key or not repository:
            raise GitHubAppError("GitHub App credentials and repository are required.")
        if base_branch.strip().lower() in PROTECTED_BASE_BRANCHES:
            raise GitHubAppError(
                "The GitHub App adapter must target a non-default working branch."
            )
        self.app_id = app_id
        self.installation_id = installation_id
        self.private_key = private_key
        self.repository = repository
        self.base_branch = base_branch
        self.api_base = api_base.rstrip("/")
        self.transport = transport or UrllibTransport()
        self._token: str | None = None
        self._token_expires_at = 0.0

    def _app_jwt(self) -> str:
        now = int(time.time())
        payload = {"iat": now - 60, "exp": now + 540, "iss": self.app_id}
        return jwt.encode(payload, self.private_key, algorithm="RS256")

    def _installation_token(self) -> str:
        if self._token and time.time() < self._token_expires_at - 60:
            return self._token
        app_jwt = self._app_jwt()
        status, body = self.transport.request(
            "POST",
            f"{self.api_base}/app/installations/{self.installation_id}/access_tokens",
            {
                "Authorization": f"Bearer {app_jwt}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        token = body.get("token") if isinstance(body, dict) else None
        if status not in {200, 201} or not isinstance(token, str) or not token:
            raise GitHubAppError("Unable to obtain a GitHub App installation token.")
        self._token = token
        self._token_expires_at = time.time() + 3300
        return token

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._installation_token()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def create_draft_pr(self, draft: Mapping[str, Any]) -> GitHubPR:
        draft_id = str(draft["id"])
        branch = f"admin/{draft_id}"
        base_ref = self.base_branch
        headers = self._headers()

        status, body = self.transport.request(
            "GET",
            f"{self.api_base}/repos/{self.repository}/git/ref/heads/{base_ref}",
            headers,
        )
        base_sha = body.get("object", {}).get("sha") if isinstance(body, dict) else None
        if status != 200 or not isinstance(base_sha, str) or not base_sha:
            raise GitHubAppError("Unable to resolve the base branch.")

        status, body = self.transport.request(
            "POST",
            f"{self.api_base}/repos/{self.repository}/git/refs",
            headers,
            {"ref": f"refs/heads/{branch}", "sha": base_sha},
        )
        if status not in {200, 201}:
            raise GitHubAppError("Unable to create the feature branch.")

        commit_payload = redact_emails(
            {
                key: value
                for key, value in draft.items()
                if key not in {"created_by", "created_by_role", "approved_by"}
            }
        )
        encoded = base64.b64encode(
            json.dumps(commit_payload, sort_keys=True, indent=2).encode("utf-8")
        ).decode("ascii")
        status, body = self.transport.request(
            "PUT",
            f"{self.api_base}/repos/{self.repository}/contents/admin-drafts/{draft_id}.json",
            headers,
            {
                "message": f"Add admin draft {draft_id}",
                "content": encoded,
                "branch": branch,
            },
        )
        commit_sha = body.get("commit", {}).get("sha") if isinstance(body, dict) else None
        if status not in {200, 201} or not isinstance(commit_sha, str) or not commit_sha:
            raise GitHubAppError("Unable to commit the admin draft.")

        status, body = self.transport.request(
            "POST",
            f"{self.api_base}/repos/{self.repository}/pulls",
            headers,
            {
                "title": redact_emails(
                    f"[Admin Draft] {draft.get('title', draft_id)}"
                ),
                "head": branch,
                "base": base_ref,
                "draft": True,
                "body": redact_emails(
                    f"Admin draft `{draft_id}` for event "
                    f"`{draft.get('event_id', '')}`.\n\n"
                    f"Submitted by role `{draft.get('created_by_role', '')}`. "
                    f"Source revision `{draft.get('source_revision', '')}`."
                ),
            },
        )
        pr_number = body.get("number") if isinstance(body, dict) else None
        pr_url = body.get("html_url") if isinstance(body, dict) else None
        if status not in {200, 201} or not isinstance(pr_number, int) or not isinstance(pr_url, str):
            raise GitHubAppError("Unable to open the draft pull request.")

        return GitHubPR(branch=branch, commit_sha=commit_sha, pr_number=pr_number, pr_url=pr_url)
