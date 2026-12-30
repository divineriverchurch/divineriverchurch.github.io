from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping, Protocol

import jwt

EMAIL_PATTERN = re.compile(
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
)
PROTECTED_BRANCHES = frozenset({"main", "master"})
PUBLIC_FIELDS = frozenset(
    {
        "target_type",
        "event_id",
        "programme_id",
        "recording_id",
        "target_id",
        "title",
        "change_type",
        "details",
        "video_links",
        "media_requests",
    }
)
PRIVATE_FIELD_NAMES = frozenset(
    {
        "actor", "approved_at", "approved_by", "approval_status",
        "approved_content_sha256", "approved_revision", "audit", "created_by",
        "created_by_role", "email", "notes", "private_notes", "review_notes",
        "source_revision", "token", "secret", "key",
    }
)
APPROVAL_METADATA = frozenset(
    {
        "approved_at", "approved_by", "approved_by_role", "approval_status",
        "approved_content_sha256", "approved_revision", "status",
        "published_at", "published_by", "published_by_role", "published_version",
        "updated_at", "pr_number", "pr_url", "commit_sha", "branch",
    }
)


class GitHubAppError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        code: str = "github_error",
        retryable: bool = True,
        step: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.step = step


def _strip_private(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_private(item)
            for key, item in value.items()
            if str(key).strip().lower() not in PRIVATE_FIELD_NAMES
        }
    if isinstance(value, list):
        return [_strip_private(item) for item in value]
    return value


def _public_payload(draft: Mapping[str, Any]) -> dict[str, Any]:
    return redact_emails(
        _strip_private(
            {
                key: draft[key]
                for key in PUBLIC_FIELDS
                if key in draft
            }
        )
    )


def public_payload_sha256(draft: Mapping[str, Any]) -> str:
    import hashlib

    encoded = json.dumps(
        _public_payload(draft), sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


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
    state: str = "open"
    draft: bool = True
    merged: bool = False
    file_sha256: Mapping[str, str] | None = None
    blob_sha256: Mapping[str, str] | None = None
    uploaded_files: tuple[str, ...] = ()
    resumed: bool = False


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

    def _gallery_file_payloads(self, payload: Mapping[str, Any]) -> dict[str, bytes]:
        request_id = payload.get("request_id")
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", request_id):
            raise GitHubAppError("An opaque gallery request ID is required.", code="invalid_payload", retryable=False)
        events = payload.get("events")
        if not isinstance(events, Mapping):
            raise GitHubAppError("Public events data is required.", code="invalid_payload", retryable=False)
        raw_files = payload.get("files") or {}
        if not isinstance(raw_files, Mapping):
            raise GitHubAppError("Public gallery files are invalid.", code="invalid_payload", retryable=False)
        files: dict[str, bytes] = {}
        for path, data in raw_files.items():
            if not isinstance(path, str):
                raise GitHubAppError("Public gallery file paths are invalid.", code="invalid_payload", retryable=False)
            allowed = path == "src/data/events.json" or bool(
                re.fullmatch(
                    r"src/assets/images/events/[a-z0-9][a-z0-9-]{0,79}/[A-Za-z0-9][A-Za-z0-9._-]{0,200}",
                    path,
                )
            )
            if not allowed or "\\" in path or "\x00" in path:
                raise GitHubAppError("The approved update contains a disallowed public file path.", code="invalid_payload", retryable=False)
            if not isinstance(data, (bytes, bytearray)):
                raise GitHubAppError("Public gallery file data is invalid.", code="invalid_payload", retryable=False)
            files[path] = bytes(data)
        files["src/data/events.json"] = (
            json.dumps(events, indent=2, ensure_ascii=False) + "\n"
        ).encode("utf-8")
        expected_hashes = payload.get("file_sha256")
        if isinstance(expected_hashes, Mapping) and expected_hashes:
            for path, digest in expected_hashes.items():
                if path in files and isinstance(digest, str):
                    actual = hashlib.sha256(files[path]).hexdigest()
                    if actual != digest:
                        raise GitHubAppError(
                            "The approved public file hash does not match its content.",
                            code="invalid_payload",
                            retryable=False,
                        )
        return files

    @staticmethod
    def _decode_contents(body: Any, *, step: str) -> tuple[str, bytes]:
        if not isinstance(body, dict):
            raise GitHubAppError("GitHub returned invalid file contents.", code="contents_lookup_failed", step=step)
        if body.get("type") not in {None, "file"}:
            raise GitHubAppError("The target path is not a regular public file.", code="publication_conflict", retryable=False, step=step)
        blob_sha = body.get("sha")
        encoded = body.get("content")
        if not isinstance(blob_sha, str) or not blob_sha or not isinstance(encoded, str):
            raise GitHubAppError("GitHub returned incomplete file metadata.", code="contents_lookup_failed", step=step)
        try:
            data = base64.b64decode(encoded, validate=False)
        except Exception as exc:
            raise GitHubAppError("GitHub returned unreadable file content.", code="contents_lookup_failed", step=step) from exc
        return blob_sha, data

    def _gallery_contents(
        self,
        headers: Mapping[str, str],
        path: str,
        ref: str,
        *,
        step: str,
    ) -> tuple[int, str | None, bytes | None]:
        encoded_path = urllib.parse.quote(path, safe="/")
        query = urllib.parse.urlencode({"ref": ref})
        status, body = self.transport.request(
            "GET",
            f"{self.api_base}/repos/{self.repository}/contents/{encoded_path}?{query}",
            headers,
        )
        if status == 404:
            return 404, None, None
        if status != 200:
            raise GitHubAppError(
                "Unable to inspect the approved public file at its exact blob SHA.",
                code="contents_lookup_failed",
                step=step,
            )
        blob_sha, data = self._decode_contents(body, step=step)
        return 200, blob_sha, data

    @staticmethod
    def _validate_existing_branch(
        compare_body: Any,
        *,
        expected_message: str,
        allowed_paths: set[str],
    ) -> None:
        if not isinstance(compare_body, dict):
            raise GitHubAppError("GitHub returned invalid branch comparison data.", code="publication_conflict", retryable=False, step="branch")
        compare_status = compare_body.get("status")
        if compare_status == "identical":
            return
        if compare_status != "ahead":
            raise GitHubAppError(
                "The existing approved update branch has diverged from the source commit; manual recovery is required.",
                code="publication_conflict",
                retryable=False,
                step="branch",
            )
        commits = compare_body.get("commits")
        if not isinstance(commits, list) or not commits or len(commits) > 250:
            raise GitHubAppError(
                "The existing approved update branch has unexpected history; manual recovery is required.",
                code="publication_conflict",
                retryable=False,
                step="branch",
            )
        ahead_by = compare_body.get("ahead_by")
        if isinstance(ahead_by, int) and ahead_by != len(commits):
            raise GitHubAppError(
                "The existing approved update branch has unexpected history; manual recovery is required.",
                code="publication_conflict",
                retryable=False,
                step="branch",
            )
        for item in commits:
            if not isinstance(item, dict):
                raise GitHubAppError("GitHub returned invalid commit data.", code="publication_conflict", retryable=False, step="branch")
            commit = item.get("commit")
            message = commit.get("message") if isinstance(commit, dict) else item.get("message")
            if not isinstance(message, str) or message.splitlines()[0].strip() != expected_message:
                raise GitHubAppError(
                    "The existing approved update branch contains foreign commits; manual recovery is required.",
                    code="publication_conflict",
                    retryable=False,
                    step="branch",
                )
        changed_files = compare_body.get("files")
        if not isinstance(changed_files, list):
            raise GitHubAppError(
                "The existing approved update branch could not be verified.",
                code="publication_conflict",
                retryable=False,
                step="branch",
            )
        for item in changed_files:
            filename = item.get("filename") if isinstance(item, dict) else None
            if not isinstance(filename, str) or filename not in allowed_paths:
                raise GitHubAppError(
                    "The existing approved update branch touches disallowed files; manual recovery is required.",
                    code="publication_conflict",
                    retryable=False,
                    step="branch",
                )

    def _find_gallery_pr(
        self,
        headers: Mapping[str, str],
        *,
        branch: str,
        base_ref: str,
    ) -> dict[str, Any] | None:
        owner = self.repository.split("/", 1)[0]
        query = urllib.parse.urlencode({"head": f"{owner}:{branch}", "state": "all"})
        status, body = self.transport.request(
            "GET",
            f"{self.api_base}/repos/{self.repository}/pulls?{query}",
            headers,
        )
        if status != 200 or not isinstance(body, list):
            raise GitHubAppError("Unable to inspect existing approved gallery pull requests.", code="pull_lookup_failed", step="pull_request")
        matches = []
        for item in body:
            if not isinstance(item, dict):
                raise GitHubAppError("GitHub returned invalid pull request data.", code="pull_lookup_failed", step="pull_request")
            head = item.get("head")
            head_ref = head.get("ref") if isinstance(head, dict) else None
            if head_ref != branch:
                continue
            base = item.get("base")
            base_ref_value = base.get("ref") if isinstance(base, dict) else None
            if base_ref_value != base_ref:
                raise GitHubAppError(
                    "An existing pull request for this update targets the wrong base branch.",
                    code="publication_conflict",
                    retryable=False,
                    step="pull_request",
                )
            matches.append(item)
        if len(matches) > 1:
            raise GitHubAppError(
                "Multiple pull requests exist for this update branch; manual recovery is required.",
                code="publication_conflict",
                retryable=False,
                step="pull_request",
            )
        return matches[0] if matches else None

    def create_gallery_pr(self, payload: Mapping[str, Any]) -> GitHubPR:
        request_id = str(payload.get("request_id") or "")
        branch = f"approved-update/{request_id}"
        base_ref = "main"
        if branch.strip().lower() in PROTECTED_BRANCHES:
            raise GitHubAppError("The pull request head must be a dedicated non-default branch.", code="invalid_payload", retryable=False)
        source_commit_sha = payload.get("source_commit_sha")
        if not isinstance(source_commit_sha, str) or not source_commit_sha.strip() or len(source_commit_sha) > 200:
            raise GitHubAppError("An exact source commit SHA is required before publication.", code="invalid_payload", retryable=False)
        files = self._gallery_file_payloads(payload)
        paths = set(files)
        file_hashes = {path: hashlib.sha256(data).hexdigest() for path, data in files.items()}
        message = f"Approved gallery update {request_id}"
        headers = self._headers()

        status, body = self.transport.request(
            "GET",
            f"{self.api_base}/repos/{self.repository}/git/ref/heads/{base_ref}",
            headers,
        )
        base_sha = body.get("object", {}).get("sha") if isinstance(body, dict) else None
        if status != 200 or not isinstance(base_sha, str) or not base_sha:
            raise GitHubAppError("Unable to resolve the base branch.", code="base_ref_unavailable", step="base_ref")
        if source_commit_sha != base_sha:
            raise GitHubAppError("The source commit is stale; reload and retry.", code="stale_source", retryable=False, step="base_ref")

        status, body = self.transport.request(
            "GET",
            f"{self.api_base}/repos/{self.repository}/git/ref/heads/{branch}",
            headers,
        )
        branch_existed = False
        if status == 404:
            create_status, _ = self.transport.request(
                "POST",
                f"{self.api_base}/repos/{self.repository}/git/refs",
                headers,
                {"ref": f"refs/heads/{branch}", "sha": base_sha},
            )
            if create_status not in {200, 201}:
                raise GitHubAppError("Unable to create the approved update branch.", code="branch_create_failed", step="branch")
        elif status == 200:
            branch_existed = True
            head_sha = body.get("object", {}).get("sha") if isinstance(body, dict) else None
            if not isinstance(head_sha, str) or not head_sha:
                raise GitHubAppError("Unable to inspect the approved update branch.", code="branch_lookup_failed", step="branch")
            if head_sha != base_sha:
                compare_ref = urllib.parse.quote(branch, safe="")
                compare_status, compare_body = self.transport.request(
                    "GET",
                    f"{self.api_base}/repos/{self.repository}/compare/{base_sha}...{compare_ref}",
                    headers,
                )
                if compare_status != 200:
                    raise GitHubAppError("Unable to verify the approved update branch history.", code="branch_lookup_failed", step="branch")
                self._validate_existing_branch(
                    compare_body,
                    expected_message=message,
                    allowed_paths=paths,
                )
        else:
            raise GitHubAppError("Unable to inspect the approved update branch.", code="branch_lookup_failed", step="branch")

        blob_shas: dict[str, str] = {}
        uploaded_paths: list[str] = []
        for path in sorted(files):
            desired = files[path]
            desired_hash = file_hashes[path]
            branch_status, branch_blob_sha, branch_data = self._gallery_contents(
                headers, path, branch, step=path
            )
            put_sha: str | None = None
            if branch_status == 200:
                assert branch_blob_sha is not None and branch_data is not None
                blob_shas[path] = branch_blob_sha
                if branch_data == desired:
                    continue
                base_status, _, base_data = self._gallery_contents(
                    headers, path, base_sha, step=path
                )
                if base_status == 200 and base_data == branch_data:
                    put_sha = branch_blob_sha
                else:
                    raise GitHubAppError(
                        "An approved update file conflicts with existing branch content; manual recovery is required.",
                        code="publication_conflict",
                        retryable=False,
                        step=path,
                    )
            else:
                base_status, _, base_data = self._gallery_contents(
                    headers, path, base_sha, step=path
                )
                if base_status == 200:
                    raise GitHubAppError(
                        "The approved update branch is missing a source file; manual recovery is required.",
                        code="publication_conflict",
                        retryable=False,
                        step=path,
                    )

            encoded = base64.b64encode(desired).decode("ascii")
            update_payload: dict[str, Any] = {
                "message": message,
                "content": encoded,
                "branch": branch,
            }
            if put_sha is not None:
                update_payload["sha"] = put_sha
            put_status, put_body = self.transport.request(
                "PUT",
                f"{self.api_base}/repos/{self.repository}/contents/{urllib.parse.quote(path, safe='/')}",
                headers,
                update_payload,
            )
            if put_status in {409, 422}:
                raise GitHubAppError(
                    "GitHub rejected an approved public file update because its exact blob SHA was missing or stale.",
                    code="blob_sha_conflict",
                    retryable=False,
                    step=path,
                )
            if put_status not in {200, 201}:
                raise GitHubAppError("Unable to commit an approved public file.", code="contents_write_failed", step=path)
            if not isinstance(put_body, dict):
                raise GitHubAppError("GitHub returned incomplete file commit metadata.", code="contents_write_failed", step=path)
            content_meta = put_body.get("content")
            commit_meta = put_body.get("commit")
            new_blob_sha = content_meta.get("sha") if isinstance(content_meta, dict) else None
            new_commit_sha = commit_meta.get("sha") if isinstance(commit_meta, dict) else None
            if not isinstance(new_blob_sha, str) or not new_blob_sha or not isinstance(new_commit_sha, str) or not new_commit_sha:
                raise GitHubAppError("GitHub did not confirm the committed blob SHA.", code="contents_write_failed", step=path)
            blob_shas[path] = new_blob_sha
            uploaded_paths.append(path)

        status, body = self.transport.request(
            "GET",
            f"{self.api_base}/repos/{self.repository}/git/ref/heads/{branch}",
            headers,
        )
        final_commit_sha = body.get("object", {}).get("sha") if isinstance(body, dict) else None
        if status != 200 or not isinstance(final_commit_sha, str) or not final_commit_sha:
            raise GitHubAppError("Unable to resolve the approved update commit.", code="branch_lookup_failed", step="branch")

        existing = self._find_gallery_pr(headers, branch=branch, base_ref=base_ref)
        if existing is not None:
            state = str(existing.get("state") or "")
            merged_at = existing.get("merged_at")
            is_merged = bool(existing.get("merged")) or bool(merged_at) or state == "merged"
            if state == "closed" and not is_merged:
                raise GitHubAppError(
                    "An existing approved gallery pull request was closed without merging; manual recovery is required.",
                    code="publication_conflict",
                    retryable=False,
                    step="pull_request",
                )
            if state not in {"open", "closed", "merged"}:
                raise GitHubAppError("GitHub returned an invalid pull request state.", code="pull_lookup_failed", step="pull_request")
            if state == "open" and existing.get("draft") is not True:
                raise GitHubAppError(
                    "The existing approved gallery pull request is not a draft.",
                    code="publication_conflict",
                    retryable=False,
                    step="pull_request",
                )
            pr_number = existing.get("number")
            pr_url = existing.get("html_url")
            if not isinstance(pr_number, int) or not isinstance(pr_url, str):
                raise GitHubAppError("GitHub returned incomplete pull request metadata.", code="pull_lookup_failed", step="pull_request")
            return GitHubPR(
                branch=branch,
                commit_sha=final_commit_sha,
                pr_number=pr_number,
                pr_url=pr_url,
                state="merged" if is_merged else state,
                draft=existing.get("draft") is True,
                merged=is_merged,
                file_sha256=file_hashes,
                blob_sha256=blob_shas,
                uploaded_files=tuple(sorted(uploaded_paths)),
                resumed=True,
            )

        file_lines = "\n".join(
            f"- `{path}`: `{file_hashes[path]}`" for path in sorted(file_hashes)
        )
        status, body = self.transport.request(
            "POST",
            f"{self.api_base}/repos/{self.repository}/pulls",
            headers,
            {
                "title": f"[Approved Gallery] {request_id}",
                "head": branch,
                "base": base_ref,
                "draft": True,
                "body": (
                    f"Approved gallery update request `{request_id}`.\n\n"
                    f"Source commit: `{source_commit_sha}`\n\n"
                    f"Manifest SHA-256: `{payload.get('manifest_sha256', '')}`\n\n"
                    f"Public files:\n{file_lines}\n\n"
                    "Draft review handoff only; never auto-merged. "
                    "Public activation requires separate deployment verification."
                ),
            },
        )
        pr_number = body.get("number") if isinstance(body, dict) else None
        pr_url = body.get("html_url") if isinstance(body, dict) else None
        if (
            status not in {200, 201}
            or not isinstance(pr_number, int)
            or not isinstance(pr_url, str)
            or body.get("draft") is not True
        ):
            raise GitHubAppError("Unable to open the approved gallery pull request.", code="pull_create_failed", step="pull_request")
        return GitHubPR(
            branch=branch,
            commit_sha=final_commit_sha,
            pr_number=pr_number,
            pr_url=pr_url,
            state="open",
            draft=True,
            merged=False,
            file_sha256=file_hashes,
            blob_sha256=blob_shas,
            uploaded_files=tuple(sorted(uploaded_paths)),
            resumed=branch_existed,
        )

    def _find_canonical_pr(
        self,
        headers: Mapping[str, str],
        *,
        branch: str,
        base_ref: str,
    ) -> dict[str, Any] | None:
        owner = self.repository.split("/", 1)[0]
        query = urllib.parse.urlencode({"head": f"{owner}:{branch}", "state": "all"})
        status, body = self.transport.request(
            "GET",
            f"{self.api_base}/repos/{self.repository}/pulls?{query}",
            headers,
        )
        if status == 404:
            return None
        if status != 200 or not isinstance(body, list):
            raise GitHubAppError(
                "Unable to inspect existing approved content pull requests.",
                code="pull_lookup_failed",
                step="pull_request",
            )
        matches = []
        for item in body:
            if not isinstance(item, dict):
                raise GitHubAppError(
                    "GitHub returned invalid pull request data.",
                    code="pull_lookup_failed",
                    step="pull_request",
                )
            head = item.get("head")
            head_ref = head.get("ref") if isinstance(head, dict) else None
            if head_ref != branch:
                continue
            base = item.get("base")
            base_ref_value = base.get("ref") if isinstance(base, dict) else None
            if base_ref_value != base_ref:
                raise GitHubAppError(
                    "An existing pull request for this update targets the wrong base branch.",
                    code="publication_conflict",
                    retryable=False,
                    step="pull_request",
                )
            matches.append(item)
        if len(matches) > 1:
            raise GitHubAppError(
                "Multiple pull requests exist for this update branch; manual recovery is required.",
                code="publication_conflict",
                retryable=False,
                step="pull_request",
            )
        return matches[0] if matches else None

    def _create_canonical_draft_pr(
        self,
        draft: Mapping[str, Any],
        target_type: str,
    ) -> GitHubPR:
        from .canonical_updates import (
            TARGET_PATHS,
            CanonicalUpdateError,
            build_canonical_update,
        )

        draft_id = str(draft["id"])
        branch = f"approved-update/{draft_id}"
        base_ref = "main"
        if branch.strip().lower() in PROTECTED_BRANCHES:
            raise GitHubAppError(
                "The pull request head must be a dedicated non-default branch.",
                code="invalid_payload",
                retryable=False,
            )
        headers = self._headers()
        status, body = self.transport.request(
            "GET",
            f"{self.api_base}/repos/{self.repository}/git/ref/heads/{base_ref}",
            headers,
        )
        base_sha = body.get("object", {}).get("sha") if isinstance(body, dict) else None
        if status != 200 or not isinstance(base_sha, str) or not base_sha:
            raise GitHubAppError(
                "Unable to resolve the main branch.",
                code="base_ref_unavailable",
                step="base_ref",
            )
        message = f"Approved content update {draft_id}"
        allowed_paths = {TARGET_PATHS[target_type]}
        if target_type == "recording":
            allowed_paths.add(TARGET_PATHS["event"])
        status, body = self.transport.request(
            "GET",
            f"{self.api_base}/repos/{self.repository}/git/ref/heads/{branch}",
            headers,
        )
        branch_existed = False
        if status == 404:
            create_status, _ = self.transport.request(
                "POST",
                f"{self.api_base}/repos/{self.repository}/git/refs",
                headers,
                {"ref": f"refs/heads/{branch}", "sha": base_sha},
            )
            if create_status not in {200, 201}:
                raise GitHubAppError(
                    "Unable to create the approved update branch.",
                    code="branch_create_failed",
                    step="branch",
                )
        elif status == 200:
            branch_existed = True
            head_sha = body.get("object", {}).get("sha") if isinstance(body, dict) else None
            if not isinstance(head_sha, str) or not head_sha:
                raise GitHubAppError(
                    "Unable to inspect the approved update branch.",
                    code="branch_lookup_failed",
                    step="branch",
                )
            if head_sha != base_sha:
                compare_ref = urllib.parse.quote(branch, safe="")
                compare_status, compare_body = self.transport.request(
                    "GET",
                    f"{self.api_base}/repos/{self.repository}/compare/{base_sha}...{compare_ref}",
                    headers,
                )
                if compare_status != 200:
                    raise GitHubAppError(
                        "Unable to verify the approved update branch history.",
                        code="branch_lookup_failed",
                        step="branch",
                    )
                self._validate_existing_branch(
                    compare_body,
                    expected_message=message,
                    allowed_paths=allowed_paths,
                )
        else:
            raise GitHubAppError(
                "Unable to inspect the approved update branch.",
                code="branch_lookup_failed",
                step="branch",
            )

        source_paths = [TARGET_PATHS[target_type]]
        if target_type == "recording":
            source_paths.append(TARGET_PATHS["event"])
        source_files: dict[str, bytes] = {}
        base_blobs: dict[str, str] = {}
        for path in source_paths:
            base_status, base_blob_sha, base_data = self._gallery_contents(
                headers, path, base_sha, step=path
            )
            if base_status != 200 or base_blob_sha is None or base_data is None:
                raise GitHubAppError(
                    "A canonical source file is unavailable on main.",
                    code="contents_lookup_failed",
                    step=path,
                )
            source_files[path] = base_data
            base_blobs[path] = base_blob_sha
        try:
            files = build_canonical_update(target_type, _public_payload(draft), source_files)
        except CanonicalUpdateError as exc:
            raise GitHubAppError(
                str(exc),
                code="invalid_payload",
                retryable=False,
            ) from exc

        file_hashes = {
            path: hashlib.sha256(data).hexdigest()
            for path, data in files.items()
        }
        blob_shas: dict[str, str] = {}
        uploaded_paths: list[str] = []
        for path in sorted(files):
            desired = files[path]
            branch_status, branch_blob_sha, branch_data = self._gallery_contents(
                headers, path, branch, step=path
            )
            if branch_status == 200:
                assert branch_blob_sha is not None and branch_data is not None
                blob_shas[path] = branch_blob_sha
                if branch_data == desired:
                    continue
                base_status, _, base_data = self._gallery_contents(
                    headers, path, base_sha, step=path
                )
                if base_status == 200 and base_data == branch_data:
                    put_sha = branch_blob_sha
                else:
                    raise GitHubAppError(
                        "An approved content file conflicts with existing branch content; manual recovery is required.",
                        code="publication_conflict",
                        retryable=False,
                        step=path,
                    )
            else:
                if branch_existed:
                    raise GitHubAppError(
                        "The approved update branch is missing a canonical source file; manual recovery is required.",
                        code="publication_conflict",
                        retryable=False,
                        step=path,
                    )
                put_sha = base_blobs[path]
            put_status, put_body = self.transport.request(
                "PUT",
                f"{self.api_base}/repos/{self.repository}/contents/{urllib.parse.quote(path, safe='/')}",
                headers,
                {
                    "message": message,
                    "content": base64.b64encode(desired).decode("ascii"),
                    "sha": put_sha,
                    "branch": branch,
                },
            )
            if put_status in {409, 422}:
                raise GitHubAppError(
                    "GitHub rejected a canonical file update because its exact blob SHA was missing or stale.",
                    code="blob_sha_conflict",
                    retryable=False,
                    step=path,
                )
            if put_status not in {200, 201} or not isinstance(put_body, dict):
                raise GitHubAppError(
                    "Unable to commit an approved canonical file.",
                    code="contents_write_failed",
                    step=path,
                )
            content_meta = put_body.get("content")
            commit_meta = put_body.get("commit")
            new_blob_sha = content_meta.get("sha") if isinstance(content_meta, dict) else None
            new_commit_sha = commit_meta.get("sha") if isinstance(commit_meta, dict) else None
            if (
                not isinstance(new_blob_sha, str)
                or not new_blob_sha
                or not isinstance(new_commit_sha, str)
                or not new_commit_sha
            ):
                raise GitHubAppError(
                    "GitHub did not confirm the committed canonical blob SHA.",
                    code="contents_write_failed",
                    step=path,
                )
            blob_shas[path] = new_blob_sha
            uploaded_paths.append(path)

        status, body = self.transport.request(
            "GET",
            f"{self.api_base}/repos/{self.repository}/git/ref/heads/{branch}",
            headers,
        )
        final_commit_sha = body.get("object", {}).get("sha") if isinstance(body, dict) else None
        if status != 200 or not isinstance(final_commit_sha, str) or not final_commit_sha:
            raise GitHubAppError(
                "Unable to resolve the approved update commit.",
                code="branch_lookup_failed",
                step="branch",
            )
        existing = self._find_canonical_pr(headers, branch=branch, base_ref=base_ref)
        if existing is not None:
            state = str(existing.get("state") or "")
            if state == "closed":
                raise GitHubAppError(
                    "An existing approved content pull request was closed without merging; manual recovery is required.",
                    code="publication_conflict",
                    retryable=False,
                    step="pull_request",
                )
            if state not in {"open", "merged"}:
                raise GitHubAppError(
                    "GitHub returned an invalid pull request state.",
                    code="pull_lookup_failed",
                    step="pull_request",
                )
            if state == "open" and existing.get("draft") is not True:
                raise GitHubAppError(
                    "The existing approved content pull request is not a draft.",
                    code="publication_conflict",
                    retryable=False,
                    step="pull_request",
                )
            pr_number = existing.get("number")
            pr_url = existing.get("html_url")
            if not isinstance(pr_number, int) or not isinstance(pr_url, str):
                raise GitHubAppError(
                    "GitHub returned incomplete pull request metadata.",
                    code="pull_lookup_failed",
                    step="pull_request",
                )
            return GitHubPR(
                branch=branch,
                commit_sha=final_commit_sha,
                pr_number=pr_number,
                pr_url=pr_url,
                state="merged" if state == "merged" else state,
                draft=existing.get("draft") is True,
                merged=state == "merged",
                file_sha256=file_hashes,
                blob_sha256=blob_shas,
                uploaded_files=tuple(sorted(uploaded_paths)),
                resumed=True,
            )
        file_lines = "\n".join(
            f"- `{path}`: `{file_hashes[path]}`" for path in sorted(file_hashes)
        )
        status, body = self.transport.request(
            "POST",
            f"{self.api_base}/repos/{self.repository}/pulls",
            headers,
            {
                "title": f"[Approved Content] {draft_id}",
                "head": branch,
                "base": base_ref,
                "draft": True,
                "body": (
                    f"Independently approved canonical content update `{draft_id}`.\n\n"
                    f"Target: `{target_type}`\n\n"
                    f"Canonical files:\n{file_lines}\n\n"
                    "Draft review handoff only; never auto-merged and never auto-published. "
                    "A human reviewer must review and merge this pull request."
                ),
            },
        )
        pr_number = body.get("number") if isinstance(body, dict) else None
        pr_url = body.get("html_url") if isinstance(body, dict) else None
        if (
            status not in {200, 201}
            or not isinstance(pr_number, int)
            or not isinstance(pr_url, str)
            or body.get("draft") is not True
        ):
            raise GitHubAppError(
                "Unable to open the approved content draft pull request.",
                code="pull_create_failed",
                step="pull_request",
            )
        return GitHubPR(
            branch=branch,
            commit_sha=final_commit_sha,
            pr_number=pr_number,
            pr_url=pr_url,
            state="open",
            draft=True,
            merged=False,
            file_sha256=file_hashes,
            blob_sha256=blob_shas,
            uploaded_files=tuple(sorted(uploaded_paths)),
            resumed=branch_existed,
        )

    def create_draft_pr(self, draft: Mapping[str, Any]) -> GitHubPR:
        try:
            from .canonical_updates import CanonicalUpdateError, normalize_target_type
            target_type = normalize_target_type(draft.get("target_type") or draft.get("kind"))
        except CanonicalUpdateError as exc:
            raise GitHubAppError(str(exc), code="invalid_payload", retryable=False) from exc
        draft_id = str(draft["id"])
        branch = f"approved-update/{draft_id}"
        base_ref = "main" if target_type else self.base_branch
        if branch.strip().lower() in PROTECTED_BRANCHES or base_ref.strip().lower() == branch.strip().lower():
            raise GitHubAppError("The pull request head must be a dedicated non-default branch.")
        if (
            draft.get("approval_status") != "approved"
            or not draft.get("approved_by")
            or draft.get("approved_by") == draft.get("created_by")
            or int(draft.get("approved_revision", -1)) != int(draft.get("revision", 0))
            or draft.get("approved_content_sha256") != public_payload_sha256(draft)
        ):
            raise GitHubAppError("Only independently approved, current revisions may open a pull request.")
        if target_type:
            return self._create_canonical_draft_pr(draft, target_type)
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

        commit_payload = {
            "request_id": draft_id,
            **_public_payload(draft),
        }
        encoded = base64.b64encode(
            json.dumps(commit_payload, sort_keys=True, indent=2).encode("utf-8")
        ).decode("ascii")
        status, body = self.transport.request(
            "PUT",
            f"{self.api_base}/repos/{self.repository}/contents/approved-public/{draft_id}.json",
            headers,
            {
                "message": f"Add approved public update {draft_id}",
                "content": encoded,
                "branch": branch,
            },
        )
        commit_sha = body.get("commit", {}).get("sha") if isinstance(body, dict) else None
        if status not in {200, 201} or not isinstance(commit_sha, str) or not commit_sha:
            raise GitHubAppError("Unable to commit the approved public update.")

        status, body = self.transport.request(
            "POST",
            f"{self.api_base}/repos/{self.repository}/pulls",
            headers,
            {
                "title": f"[Approved Public Update] {draft_id}",
                "head": branch,
                "base": base_ref,
                "draft": True,
                "body": (
                    f"Approved public update request `{draft_id}`.\n\n"
                    "This pull request is a review handoff only; it is never "
                    "auto-merged and contains allow-listed public fields."
                ),
            },
        )
        pr_number = body.get("number") if isinstance(body, dict) else None
        pr_url = body.get("html_url") if isinstance(body, dict) else None
        if status not in {200, 201} or not isinstance(pr_number, int) or not isinstance(pr_url, str):
            raise GitHubAppError("Unable to open the draft pull request.")

        return GitHubPR(branch=branch, commit_sha=commit_sha, pr_number=pr_number, pr_url=pr_url)
