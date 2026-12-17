# Prototype 4 Admin and Media Operations Guide

The admin service (`admin_worker`) is server-side only. Public pages and client JavaScript must never contain GitHub App credentials, staff allow-lists, Cloudflare Access configuration, audit logs, private gallery backups, or draft content.

## Roles and permissions

Defined in `admin_worker/rbac.py`:

| Capability | Media Editor | Content Approver | Administrator | Developer | Automation |
| --- | --- | --- | --- | --- | --- |
| Read drafts/gallery | Yes | Yes | Yes | Yes | Yes |
| Submit draft | Yes | No | Yes | Yes | Yes |
| Request preview | Yes | Yes | Yes | Yes | No |
| Approve content | No | Yes | Yes | No | No |
| Modify code/template/script drafts | No | No | Yes | Yes | No |
| Request gallery replacement | Yes | No | Yes | Yes | Yes |
| Approve gallery replacement | No | Yes | Yes | No | No |
| Publish gallery replacement | Yes | No | Yes | Yes | No |
| Roll back gallery | No | No | Yes | Yes | No |
| Request/approve gallery cleanup | No | No | Yes | No | No |

Additional enforced rules:

- Approval requires a named independent approver; self-approval is rejected.
- Cleanup request and cleanup approval require an independent administrator.
- Actor, role, timestamps, source revision, and approval metadata come from verified server context; client-supplied values are ignored.
- Every mutating request requires `X-CSRF-Token` issued by `POST /admin/session`; origin checks apply when `ADMIN_ALLOWED_ORIGIN` is configured.
- Mock authentication is allowed only for `ADMIN_ENV=local` or `test` with no Cloudflare environment markers. Production, preview, staging, and Cloudflare environments reject mock auth.

## Deployment boundary and configuration

Put `admin_worker.wsgi:application` behind Cloudflare Access and require Access on every admin route. Keep secrets in the server secret store. Do not commit real staff email addresses or role maps.

### Configuration placeholders

| Variable | Placeholder / rule |
| --- | --- |
| `ADMIN_ENV` | `production` in production; `local` only for local development |
| `ADMIN_AUTH_MODE` | `cloudflare` in production; `mock` only locally |
| `CF_ACCESS_TEAM_DOMAIN` | `REPLACE_WITH_TEAM.cloudflareaccess.com` |
| `CF_ACCESS_ISSUER` | `https://REPLACE_WITH_TEAM.cloudflareaccess.com` |
| `CF_ACCESS_AUD` | `REPLACE_WITH_ACCESS_APPLICATION_AUDIENCE` |
| `CF_ACCESS_JWKS_URL` | Optional override; defaults to the team certificate URL |
| `ADMIN_ROLE_MAP` | JSON object mapping staff emails to roles; real values only in server secrets |
| `ADMIN_CSRF_SECRET` | Long random secret, minimum 16 characters |
| `ADMIN_ALLOWED_ORIGIN` | `https://REPLACE_WITH_ADMIN_ORIGIN` |
| `ADMIN_GITHUB_REPOSITORY` | `REPLACE_WITH_OWNER/REPOSITORY` |
| `ADMIN_BASE_BRANCH` | `joels-branch` for current Prototype 4 workflow |
| `ADMIN_SOURCE_REVISION` | Server-provided commit SHA (fallback `GITHUB_SHA` / `CF_PAGES_COMMIT_SHA`) |
| `ADMIN_AUDIT_PATH` | `REPLACE_WITH_PRIVATE_AUDIT_LOG_PATH` |
| `ADMIN_GALLERY_BACKUP_ROOT` | `REPLACE_WITH_PRIVATE_GALLERY_BACKUP_ROOT` (alias `ADMIN_GALLERY_STORAGE_ROOT`) |
| `ADMIN_GALLERY_CLEANUP_DAYS` | `90` or greater; defaults to `90` and is clamped to minimum `90` |
| `ADMIN_GALLERY_MAX_FILE_BYTES` | `10485760` default |
| `ADMIN_GALLERY_MAX_TOTAL_BYTES` | `52428800` default |
| `ADMIN_GALLERY_MAX_DIMENSION` | `12000` default |
| `GITHUB_APP_ID` | `REPLACE_WITH_GITHUB_APP_ID` |
| `GITHUB_APP_INSTALLATION_ID` | `REPLACE_WITH_GITHUB_APP_INSTALLATION_ID` |
| `GITHUB_APP_PRIVATE_KEY` | PEM from secret store; never commit |

`DEC-03` remains open until the Cloudflare Access team/application, staff email allow-list, GitHub App permissions, and private gallery backup storage are actually configured and verified.

## Content draft and approval operations

1. Editor/administrator/developer/automation submits a draft via `POST /admin/drafts`.
2. Approver/administrator requests preview via `POST /admin/preview` and reviews the proposed change.
3. Approver/administrator approves via `POST /admin/approve`; self-approval is rejected and approval metadata is server-derived.
4. Approved content is sent through the GitHub App adapter as a draft pull request against the configured base branch (`joels-branch`). The adapter creates `admin/<draft_id>` and never commits directly to `main`.
5. Review the draft PR, allow CI/tests to pass, then merge through the normal owner-approved workflow.
6. Code, template, or script drafts require `modify_code` permission (administrator or developer) even if submitted by another role.

Audit entries record actor, role, source revision, timestamp, action, and target. Never hand-edit audit logs.

## Gallery replacement and publishing

Endpoints under `/admin/gallery/...`:

| Method | Path | Permission |
| --- | --- | --- |
| `GET` | `/admin/gallery/events/{event_id}` | Read gallery manifest/state |
| `POST` | `/admin/gallery/replacements` | Request replacement; requires active `expected_manifest_sha256` and source revision |
| `POST` | `/admin/gallery/replacements/{id}/approve` | Independent approval by content approver or administrator |
| `POST` | `/admin/gallery/replacements/{id}/publish` | Atomic publish with verified backup |
| `POST` | `/admin/gallery/rollback` | Administrator or developer rollback to previous/pinned version |
| `POST` | `/admin/gallery/cleanup/preview` | Administrator preview |
| `POST` | `/admin/gallery/cleanup/requests` | Administrator cleanup request |
| `POST` | `/admin/gallery/cleanup/requests/{id}/approve` | Independent administrator cleanup approval |

Replacement procedure:

1. Confirm the active manifest hash and checked-out Git revision.
2. Upload approved images. Requests are rejected if:
   - file type does not match image signature;
   - dimensions exceed limits, or file size/total size exceeds limits;
   - path traversal or duplicate paths are present;
   - image count does not match `expected_image_count`;
   - poster handling violates the preserve-poster rule.
3. Service writes a verified private backup of the active version and manifest before creating a preview request. Corrupted or unreadable backups fail closed and leave the active manifest unchanged (`AT23`, `AT24`).
4. A different approver approves the preview (`AT25`).
5. Editor/administrator/developer publishes atomically. The new version keeps the approved poster and writes new gallery files; manifest hashes and backup metadata are audited.
6. If anything is wrong, administrator/developer calls rollback with `expected_manifest_sha256` (and optional `target_version`). Rollback verifies the target manifest hash and reads all version files before switching state (`AT25`, `AT29`).

Gallery cleanup gate:

- Minimum retention is 90 days from backup creation; earlier cleanup is rejected even for administrators (`AT26`).
- Cleanup requires a request and an independent second administrator approval (`AT27`).
- Destructive cleanup is disabled when private backup storage is not configured.
- Cleanup is blocked if backup files are still referenced by the active version or pending rollback version.
- Stale revisions and concurrent publishes are serialized (`AT28`).

### Local admin start

```bash
export ADMIN_ENV=local
export ADMIN_AUTH_MODE=mock
export ADMIN_CSRF_SECRET='replace-with-at-least-16-random-characters'
export ADMIN_ROLE_MAP='{"you@example.test":"administrator"}'
export ADMIN_SOURCE_REVISION=local-dev
python3 -c "from wsgiref.simple_server import make_server; from admin_worker.wsgi import application; make_server('127.0.0.1', 8001, application).serve_forever()"
```

For gallery operations also set `ADMIN_GALLERY_BACKUP_ROOT` to a private local directory. Local mock sessions use `POST /admin/session` with `X-Mock-Email: you@example.test`.

## Staff access revocation procedure

Use this runbook when a staff member changes role, leaves the team, or a credential is suspected compromised:

1. Remove or disable the person in the Cloudflare Access application policy.
2. Remove or update their entry in the server-side `ADMIN_ROLE_MAP`; do not place real emails in repository files.
3. Rotate `ADMIN_CSRF_SECRET` if session/CSRF exposure is possible.
4. Rotate Cloudflare Access application secrets/audience only through the Cloudflare dashboard or secret store.
5. For GitHub App compromise, revoke the installation token/private key, rotate `GITHUB_APP_PRIVATE_KEY`, update `GITHUB_APP_ID` / `GITHUB_APP_INSTALLATION_ID` if needed, and review GitHub App audit events and branches under `admin/*`.
6. Review `ADMIN_AUDIT_PATH` entries for actions by the revoked actor; preserve a copy before any retention cleanup.
7. Confirm unauthenticated and revoked-email requests receive 401/403 with no side effects (`AT20`).
8. If private gallery backups are stored externally, rotate access credentials and verify backup hashes before continuing operations.
9. Run `python3 -m pytest -q` (48 tests) and confirm no secrets or staff allow-lists exist in `dist/` (`REG05`).

## Operational guardrails

- Never commit real staff emails, access tokens, private keys, audit logs, or private backup paths.
- Never publish draft content directly to `main`; use draft PR review and owner approval.
- Never delete gallery backups before the 90-day gate and independent approval.
- Keep `dist/` generated by `build.py`; never hand-edit output.
- Keep `events_2026` staging fixtures separate from public `events.json`.
